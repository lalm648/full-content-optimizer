"""Generation jobs: preflight estimation, creation, control (pause/resume/
cancel/retry), monitoring. Single-product generation is a job of one item."""
import secrets
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.api.v1.products import build_product_filters
from app.models.ai import AIModel, PromptTemplate
from app.models.enums import GenerationField, JobItemStatus, JobStatus
from app.models.generation import GenerationJob, GenerationJobItem, QueueEvent
from app.models.product import Product
from app.services.activity import log_activity
from app.services.ai.prompts import estimate_tokens_for_product

router = APIRouter(prefix="/api/generation", tags=["generation"])

VALID_FIELDS = {f.value for f in GenerationField}
MAX_JOB_PRODUCTS = 50_000


class ProductSelection(BaseModel):
    """Either explicit ids or a saved filter — mirrors the product table."""
    product_ids: list[uuid.UUID] | None = None
    filters: dict | None = None
    limit: int | None = Field(default=None, ge=1, le=MAX_JOB_PRODUCTS)


class GenerationOptions(BaseModel):
    language: str = "en"
    tone: str | None = None
    market: str | None = None
    instructions: str | None = Field(default=None, max_length=2000)
    keywords: list[str] = []
    title_max_chars: int = Field(default=80, ge=30, le=200)
    versions: int = Field(default=1, ge=1, le=3)
    skip_products_with_pending_drafts: bool = True
    only_empty_fields: bool = False


class JobCreateRequest(BaseModel):
    selection: ProductSelection
    fields: list[str] = Field(min_length=1)
    options: GenerationOptions = GenerationOptions()
    ai_model_id: uuid.UUID | None = None
    prompt_template_id: uuid.UUID | None = None
    dry_run: bool = False   # preflight only — returns the §9 summary


async def _resolve_selection(db, selection: ProductSelection) -> list[uuid.UUID]:
    if selection.product_ids:
        rows = (await db.scalars(
            select(Product.id).where(Product.id.in_(selection.product_ids),
                                     Product.is_deleted.is_(False))
        )).all()
        return list(rows)
    filters = selection.filters or {}
    clauses = build_product_filters(
        search=filters.get("search"),
        store_id=uuid.UUID(filters["store_id"]) if filters.get("store_id") else None,
        import_file_id=uuid.UUID(filters["import_file_id"]) if filters.get("import_file_id") else None,
        import_batch_id=uuid.UUID(filters["import_batch_id"]) if filters.get("import_batch_id") else None,
        source=filters.get("source"),
        vendor=filters.get("vendor"),
        brand=filters.get("brand"),
        product_type=filters.get("product_type"),
        category=filters.get("category"),
        status_filter=filters.get("status"),
        content_status=filters.get("content_status"),
        max_score=filters.get("max_score"),
        min_score=filters.get("min_score"),
        missing=filters.get("missing"),
        sku=filters.get("sku"),
        issue_code=filters.get("issue_code"),
    )
    q = select(Product.id).where(*clauses).order_by(Product.id)
    if selection.limit:
        q = q.limit(selection.limit)
    else:
        q = q.limit(MAX_JOB_PRODUCTS)
    return list((await db.scalars(q)).all())


@router.post("/jobs", status_code=201, dependencies=[require_permission("generation.run")])
async def create_job(body: JobCreateRequest, db: DB, user: CurrentUser):
    fields = [f for f in body.fields if f in VALID_FIELDS]
    invalid = set(body.fields) - set(fields)
    if invalid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Unknown fields: {sorted(invalid)}")

    product_ids = await _resolve_selection(db, body.selection)
    if not product_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Selection matched no products")

    # Exclusions: locked products / pending drafts (spec §9 preflight)
    excluded: dict[str, int] = {}
    if body.options.skip_products_with_pending_drafts:
        from app.models.enums import FieldStatus
        from app.models.generation import GeneratedField
        pending = set((await db.scalars(
            select(GeneratedField.product_id).where(
                GeneratedField.product_id.in_(product_ids),
                GeneratedField.field_name.in_(fields),
                GeneratedField.status.in_([FieldStatus.GENERATED_DRAFT,
                                           FieldStatus.NEEDS_REVIEW]),
            )
        )).all())
        if pending:
            excluded["pending_drafts"] = len(pending)
            product_ids = [pid for pid in product_ids if pid not in pending]

    locked_rows = (await db.execute(
        select(Product.id, Product.locked_fields).where(
            Product.id.in_(product_ids), Product.locked_fields.isnot(None))
    )).all()
    fully_locked = {pid for pid, locked in locked_rows
                    if locked and set(fields) <= set(locked)}
    if fully_locked:
        excluded["all_fields_locked"] = len(fully_locked)
        product_ids = [pid for pid in product_ids if pid not in fully_locked]

    if not product_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "All selected products were excluded "
                            f"({excluded})")

    # Token estimate from a sample (cheap even for 10k-product jobs)
    sample = (await db.scalars(
        select(Product).where(Product.id.in_(product_ids[:25]))
    )).all()
    per_product = (
        sum(estimate_tokens_for_product(p, fields) for p in sample) / max(1, len(sample))
    )
    estimated_tokens = int(per_product * len(product_ids) * body.options.versions)
    estimated_requests = len(product_ids) * body.options.versions

    model = None
    if body.ai_model_id:
        model = await db.get(AIModel, body.ai_model_id)
        if model is None or not model.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "AI model unavailable")
    template = None
    if body.prompt_template_id:
        template = await db.get(PromptTemplate, body.prompt_template_id)
        if template is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Prompt template not found")

    summary = {
        "product_count": len(product_ids),
        "field_count": len(fields),
        "fields": fields,
        "estimated_requests": estimated_requests,
        "estimated_tokens": estimated_tokens,
        "excluded": excluded,
        "model": model.display_name or model.name if model else "default chain",
        "versions": body.options.versions,
    }
    if body.dry_run:
        return {"dry_run": True, **summary}

    job = GenerationJob(
        batch_id=f"gen-{secrets.token_hex(6)}",
        created_by=user.id,
        fields=fields,
        options=body.options.model_dump(),
        prompt_template_id=body.prompt_template_id,
        prompt_version=template.current_version if template else None,
        ai_model_id=body.ai_model_id,
        status=JobStatus.PENDING,
        product_count=len(product_ids),
        estimated_requests=estimated_requests,
        estimated_tokens=estimated_tokens,
    )
    db.add(job)
    await db.flush()
    # Chunked bulk insert of items
    for i in range(0, len(product_ids), 1000):
        await db.execute(
            GenerationJobItem.__table__.insert(),
            [{"id": uuid.uuid4(), "job_id": job.id, "product_id": pid,
              "status": JobItemStatus.PENDING, "retry_count": 0,
              "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC)}
             for pid in product_ids[i:i + 1000]],
        )
    await log_activity(db, "generation_job_created", user_id=user.id,
                       user_email=user.email, entity_type="generation_job",
                       entity_id=job.id, batch_id=job.batch_id, detail=summary)
    await db.commit()

    from app.workers.dispatch import dispatch
    from app.workers.tasks.generation import dispatch_generation_job
    mode = dispatch(dispatch_generation_job, str(job.id))
    return {"job_id": str(job.id), "batch_id": job.batch_id, "execution": mode,
            **summary}


class SingleProductRequest(BaseModel):
    product_id: uuid.UUID
    fields: list[str] = Field(min_length=1)
    options: GenerationOptions = GenerationOptions()
    ai_model_id: uuid.UUID | None = None
    prompt_template_id: uuid.UUID | None = None


@router.post("/single", status_code=201, dependencies=[require_permission("generation.run")])
async def generate_single(body: SingleProductRequest, db: DB, user: CurrentUser):
    request = JobCreateRequest(
        selection=ProductSelection(product_ids=[body.product_id]),
        fields=body.fields,
        options=body.options,
        ai_model_id=body.ai_model_id,
        prompt_template_id=body.prompt_template_id,
    )
    request.options.skip_products_with_pending_drafts = False
    return await create_job(request, db, user)


def _job_row(job: GenerationJob) -> dict:
    return {
        "id": str(job.id),
        "batch_id": job.batch_id,
        "job_type": job.job_type,
        "fields": job.fields,
        "status": job.status,
        "product_count": job.product_count,
        "completed_count": job.completed_count,
        "failed_count": job.failed_count,
        "skipped_count": job.skipped_count,
        "pending_count": job.pending_count,
        "progress": round(
            100.0 * (job.completed_count + job.failed_count + job.skipped_count)
            / job.product_count, 1) if job.product_count else 0.0,
        "estimated_tokens": job.estimated_tokens,
        "tokens_used": job.tokens_used,
        "worker_name": job.worker_name,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "options": job.options,
    }


@router.get("/jobs", dependencies=[require_permission("products.read")])
async def list_jobs(db: DB, page: Page,
                    job_status: Annotated[str | None, Query(alias="status")] = None):
    clauses = []
    if job_status:
        clauses.append(GenerationJob.status == job_status)
    total = (await db.execute(
        select(func.count()).select_from(GenerationJob).where(*clauses)
    )).scalar() or 0
    jobs = (await db.scalars(
        select(GenerationJob).where(*clauses)
        .order_by(GenerationJob.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_job_row(j) for j in jobs], total, page)


@router.get("/jobs/{job_id}", dependencies=[require_permission("products.read")])
async def get_job(job_id: uuid.UUID, db: DB):
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    events = (await db.scalars(
        select(QueueEvent).where(QueueEvent.job_id == job_id)
        .order_by(QueueEvent.created_at.desc()).limit(50)
    )).all()
    failed_items = (await db.scalars(
        select(GenerationJobItem).where(
            GenerationJobItem.job_id == job_id,
            GenerationJobItem.status.in_([JobItemStatus.FAILED,
                                          JobItemStatus.DEAD_LETTER]),
        ).limit(100)
    )).all()
    return {
        **_job_row(job),
        "events": [
            {"event": e.event, "detail": e.detail, "worker": e.worker_name,
             "created_at": e.created_at.isoformat()}
            for e in events
        ],
        "failed_items": [
            {"id": str(i.id), "product_id": str(i.product_id),
             "error_code": i.error_code, "error_message": i.error_message,
             "retry_count": i.retry_count, "status": i.status}
            for i in failed_items
        ],
    }


@router.post("/jobs/{job_id}/pause", dependencies=[require_permission("generation.run")])
async def pause_job(job_id: uuid.UUID, db: DB, user: CurrentUser):
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.status != JobStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Job is {job.status}, not running")
    job.status = JobStatus.PAUSED
    job.paused_at = datetime.now(UTC)
    await log_activity(db, "generation_job_paused", user_id=user.id,
                       user_email=user.email, entity_type="generation_job",
                       entity_id=job.id, batch_id=job.batch_id)
    await db.commit()
    return _job_row(job)


@router.post("/jobs/{job_id}/resume", dependencies=[require_permission("generation.run")])
async def resume_job(job_id: uuid.UUID, db: DB, user: CurrentUser):
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.status not in (JobStatus.PAUSED, JobStatus.FAILED):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Job is {job.status}")
    job.status = JobStatus.RUNNING
    await log_activity(db, "generation_job_resumed", user_id=user.id,
                       user_email=user.email, entity_type="generation_job",
                       entity_id=job.id, batch_id=job.batch_id)
    await db.commit()
    from app.workers.dispatch import dispatch
    from app.workers.tasks.generation import dispatch_generation_job
    dispatch(dispatch_generation_job, str(job.id))
    return _job_row(job)


@router.post("/jobs/{job_id}/cancel", dependencies=[require_permission("generation.run")])
async def cancel_job(job_id: uuid.UUID, db: DB, user: CurrentUser):
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.status in (JobStatus.COMPLETED, JobStatus.CANCELLED):
        return _job_row(job)
    job.status = JobStatus.CANCELLED
    job.cancelled_at = datetime.now(UTC)
    await log_activity(db, "generation_job_cancelled", user_id=user.id,
                       user_email=user.email, entity_type="generation_job",
                       entity_id=job.id, batch_id=job.batch_id)
    await db.commit()
    return _job_row(job)


class RetryRequest(BaseModel):
    item_ids: list[uuid.UUID] | None = None


@router.post("/jobs/{job_id}/retry-failed", dependencies=[require_permission("generation.run")])
async def retry_failed(job_id: uuid.UUID, body: RetryRequest, db: DB, user: CurrentUser):
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    await log_activity(db, "generation_job_retry_failed", user_id=user.id,
                       user_email=user.email, entity_type="generation_job",
                       entity_id=job.id, batch_id=job.batch_id)
    await db.commit()
    from app.workers.dispatch import dispatch
    from app.workers.tasks.generation import retry_failed_items
    dispatch(retry_failed_items, str(job_id),
             [str(i) for i in body.item_ids] if body.item_ids else None)
    return {"detail": "retry dispatched"}
