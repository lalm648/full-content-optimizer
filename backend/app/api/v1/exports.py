"""Export center (spec §18): create export jobs, validation report, download."""
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import ExportStatus
from app.models.imports import ImportFile
from app.models.jobs import ExportJob
from app.services.activity import log_activity
from app.workers.dispatch import dispatch

router = APIRouter(prefix="/api/exports", tags=["exports"])


class ExportCreateRequest(BaseModel):
    import_file_id: uuid.UUID
    fields: list[str] | None = None   # None = all approved fields


@router.post("", status_code=202, dependencies=[require_permission("exports.run")])
async def create_export(body: ExportCreateRequest, db: DB, user: CurrentUser):
    import_file = await db.get(ImportFile, body.import_file_id)
    if import_file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import file not found")
    job = ExportJob(
        created_by=user.id,
        import_file_id=import_file.id,
        store_id=import_file.store_id,
        export_kind="csv_replay",
        options={"fields": body.fields} if body.fields else {},
        status=ExportStatus.PENDING,
    )
    db.add(job)
    await log_activity(db, "export_created", user_id=user.id, user_email=user.email,
                       entity_type="export_job", entity_id=job.id,
                       detail={"import_file": import_file.original_filename,
                               "fields": body.fields})
    await db.commit()
    from app.workers.tasks.exports import run_export_job
    dispatch(run_export_job, str(job.id))
    return {"export_id": str(job.id), "status": "pending"}


def _row(job: ExportJob) -> dict:
    return {
        "id": str(job.id),
        "export_kind": job.export_kind,
        "status": job.status,
        "filename": job.output_filename,
        "row_count": job.row_count,
        "product_count": job.product_count,
        "variant_count": job.variant_count,
        "changed_field_count": job.changed_field_count,
        "is_shopify_ready": job.is_shopify_ready,
        "validation_report": job.validation_report,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat(),
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


@router.get("", dependencies=[require_permission("products.read")])
async def list_exports(db: DB, page: Page):
    total = (await db.execute(select(func.count()).select_from(ExportJob))).scalar() or 0
    jobs = (await db.scalars(
        select(ExportJob).order_by(ExportJob.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_row(j) for j in jobs], total, page)


@router.get("/{export_id}", dependencies=[require_permission("products.read")])
async def get_export(export_id: uuid.UUID, db: DB):
    job = await db.get(ExportJob, export_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Export not found")
    return _row(job)


@router.get("/{export_id}/download", dependencies=[require_permission("exports.run")])
async def download_export(export_id: uuid.UUID, db: DB, user: CurrentUser):
    job = await db.get(ExportJob, export_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Export not found")
    if job.status not in (ExportStatus.READY, ExportStatus.READY_WITH_WARNINGS,
                          ExportStatus.BLOCKED):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Export is not ready (status: {job.status})")
    if not job.output_path or not Path(job.output_path).exists():
        raise HTTPException(status.HTTP_410_GONE, "Export file no longer exists")
    await log_activity(db, "export_downloaded", user_id=user.id,
                       user_email=user.email, entity_type="export_job",
                       entity_id=job.id)
    await db.commit()
    return FileResponse(
        job.output_path,
        media_type="text/csv",
        filename=job.output_filename or "export.csv",
    )
