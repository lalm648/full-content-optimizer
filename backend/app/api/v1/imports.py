"""CSV/XLSX upload and import batches. Uploaded originals are immutable."""
import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.core.config import settings
from app.models.enums import JobStatus
from app.models.imports import ImportBatch, ImportFile
from app.services.activity import log_activity
from app.services.csv_sniffer import sniff_file

router = APIRouter(prefix="/api/imports", tags=["imports"])

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".txt", ".tsv"}
ALLOWED_MIME_PREFIXES = (
    "text/csv", "text/plain", "text/tab-separated-values",
    "application/csv", "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/octet-stream",
)
UPLOAD_CHUNK = 1 << 20


@router.post("/upload", status_code=201,
             dependencies=[require_permission("imports.write")])
async def upload_file(
    db: DB,
    user: CurrentUser,
    file: UploadFile = File(...),
    store_id: uuid.UUID | None = None,
):
    filename = file.filename or "upload.csv"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
    if file.content_type and not any(
        file.content_type.startswith(p) for p in ALLOWED_MIME_PREFIXES
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Unsupported MIME type '{file.content_type}'")

    file_id = uuid.uuid4()
    dest_dir = Path(settings.storage_dir) / "originals" / str(file_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    max_bytes = settings.max_upload_mb * 1024 * 1024
    hasher = hashlib.sha256()
    size = 0
    with dest.open("wb") as out:
        while chunk := await file.read(UPLOAD_CHUNK):
            size += len(chunk)
            if size > max_bytes:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                    f"File exceeds {settings.max_upload_mb} MB limit")
            hasher.update(chunk)
            out.write(chunk)
    dest.chmod(0o444)  # immutable original (spec §18)

    try:
        sniff = sniff_file(dest, file.content_type or "")
    except Exception as exc:
        dest.chmod(0o644)
        dest.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Could not read file structure: {exc}")
    if not sniff.columns:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "No header row detected in file")

    import_file = ImportFile(
        id=file_id,
        store_id=store_id,
        uploaded_by=user.id,
        original_filename=filename,
        storage_path=str(dest),
        sha256=hasher.hexdigest(),
        size_bytes=size,
        mime_type=file.content_type or "application/octet-stream",
        encoding=sniff.encoding,
        has_bom=sniff.has_bom,
        delimiter=sniff.delimiter,
        quote_char=sniff.quote_char,
        line_ending=sniff.line_ending,
        header_row_index=sniff.header_row_index,
        columns=sniff.columns,
        is_shopify_format=sniff.is_shopify_format,
        handle_column=sniff.handle_column,
        sku_column=sniff.sku_column,
        detection_report=sniff.report,
    )
    db.add(import_file)
    await log_activity(db, "file_uploaded", user_id=user.id, user_email=user.email,
                       entity_type="import_file", entity_id=file_id,
                       new_value=filename,
                       detail={"size_bytes": size, "sha256": hasher.hexdigest(),
                               "shopify_format": sniff.is_shopify_format})
    await db.commit()

    return {
        "id": str(file_id),
        "filename": filename,
        "size_bytes": size,
        "sha256": hasher.hexdigest(),
        "detection": {
            "encoding": sniff.encoding,
            "has_bom": sniff.has_bom,
            "delimiter": sniff.delimiter,
            "line_ending": repr(sniff.line_ending),
            "header_row_index": sniff.header_row_index,
            "columns": sniff.columns,
            "is_shopify_format": sniff.is_shopify_format,
            "handle_column": sniff.handle_column,
            "sku_column": sniff.sku_column,
            "custom_columns": sniff.report.get("custom_columns", []),
        },
    }


@router.post("/{file_id}/start", status_code=202,
             dependencies=[require_permission("imports.write")])
async def start_import(file_id: uuid.UUID, db: DB, user: CurrentUser):
    import_file = await db.get(ImportFile, file_id)
    if import_file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

    running = (await db.scalars(
        select(ImportBatch).where(
            ImportBatch.import_file_id == file_id,
            ImportBatch.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
    )).first()
    if running:
        return {"batch_id": str(running.id), "status": running.status,
                "detail": "import already in progress"}

    batch = ImportBatch(import_file_id=file_id, store_id=import_file.store_id,
                        source="csv", status=JobStatus.PENDING)
    db.add(batch)
    await log_activity(db, "csv_import_started", user_id=user.id,
                       user_email=user.email, entity_type="import_batch",
                       entity_id=batch.id)
    await db.commit()

    from app.workers.dispatch import dispatch
    from app.workers.tasks.imports import process_import_file
    mode = dispatch(process_import_file, str(batch.id))
    return {"batch_id": str(batch.id), "status": "pending", "execution": mode}


@router.get("", dependencies=[require_permission("products.read")])
async def list_imports(db: DB, page: Page):
    total = (await db.execute(select(func.count()).select_from(ImportFile))).scalar() or 0
    files = (await db.scalars(
        select(ImportFile).order_by(ImportFile.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    batches_by_file: dict = {}
    if files:
        batches = (await db.scalars(
            select(ImportBatch).where(
                ImportBatch.import_file_id.in_([f.id for f in files]))
            .order_by(ImportBatch.created_at.desc())
        )).all()
        for b in batches:
            batches_by_file.setdefault(b.import_file_id, []).append(b)

    return paged_response([
        {
            "id": str(f.id),
            "filename": f.original_filename,
            "size_bytes": f.size_bytes,
            "is_shopify_format": f.is_shopify_format,
            "columns": len(f.columns or []),
            "created_at": f.created_at.isoformat(),
            "batches": [
                {"id": str(b.id), "status": b.status,
                 "total_rows": b.total_rows, "processed_rows": b.processed_rows,
                 "products": b.total_products, "variants": b.total_variants,
                 "images": b.total_images, "errors": b.error_count,
                 "started_at": b.started_at.isoformat() if b.started_at else None,
                 "completed_at": b.completed_at.isoformat() if b.completed_at else None}
                for b in batches_by_file.get(f.id, [])
            ],
        }
        for f in files
    ], total, page)


@router.get("/batches/{batch_id}", dependencies=[require_permission("products.read")])
async def get_batch(batch_id: uuid.UUID, db: DB):
    batch = await db.get(ImportBatch, batch_id)
    if batch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Batch not found")
    return {
        "id": str(batch.id),
        "import_file_id": str(batch.import_file_id) if batch.import_file_id else None,
        "status": batch.status,
        "total_rows": batch.total_rows,
        "processed_rows": batch.processed_rows,
        "products": batch.total_products,
        "variants": batch.total_variants,
        "images": batch.total_images,
        "error_count": batch.error_count,
        "errors": batch.errors or [],
        "started_at": batch.started_at.isoformat() if batch.started_at else None,
        "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
    }
