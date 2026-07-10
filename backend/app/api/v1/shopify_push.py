"""Shopify update jobs: final summary preview, queueing, results (spec §19)."""
import uuid
from collections import defaultdict

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import FieldStatus, JobStatus
from app.models.generation import GeneratedField
from app.models.jobs import ShopifyUpdateJob
from app.models.product import Product
from app.models.store import ShopifyConnection
from app.services.activity import log_activity
from app.workers.dispatch import dispatch

router = APIRouter(prefix="/api/shopify", tags=["shopify"])

PUSHABLE = [FieldStatus.APPROVED, FieldStatus.READY_FOR_SHOPIFY,
            FieldStatus.SHOPIFY_UPDATE_FAILED]


class PushRequest(BaseModel):
    store_id: uuid.UUID
    generated_field_ids: list[uuid.UUID] | None = Field(default=None, max_length=10_000)
    product_ids: list[uuid.UUID] | None = None
    fields: list[str] | None = None      # limit to specific field names
    dry_run: bool = False


async def _resolve_pushable(db, body: PushRequest) -> list[GeneratedField]:
    clauses = [GeneratedField.status.in_(PUSHABLE)]
    if body.generated_field_ids:
        clauses.append(GeneratedField.id.in_(body.generated_field_ids))
    if body.product_ids:
        clauses.append(GeneratedField.product_id.in_(body.product_ids))
    if body.fields:
        clauses.append(GeneratedField.field_name.in_(body.fields))
    clauses.append(GeneratedField.product_id.in_(
        select(Product.id).where(Product.store_id == body.store_id)
    ))
    return list((await db.scalars(select(GeneratedField).where(*clauses))).all())


@router.post("/push", status_code=202, dependencies=[require_permission("shopify.push")])
async def push_to_shopify(body: PushRequest, db: DB, user: CurrentUser):
    connection = (await db.scalars(
        select(ShopifyConnection).where(ShopifyConnection.store_id == body.store_id)
    )).first()
    if connection is None or not connection.is_connected:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Store has no active Shopify connection")

    fields = await _resolve_pushable(db, body)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "No approved fields match the selection — only approved "
                            "content can be pushed")

    by_product: dict = defaultdict(list)
    for f in fields:
        by_product[f.product_id].append(f.field_name)
    summary = {
        "store_id": str(body.store_id),
        "product_count": len(by_product),
        "field_count": len(fields),
        "fields_by_name": dict(
            sorted(
                ((name, sum(1 for f in fields if f.field_name == name))
                 for name in {f.field_name for f in fields}),
            )
        ),
    }
    if body.dry_run:
        return {"dry_run": True, **summary}

    job = ShopifyUpdateJob(
        store_id=body.store_id,
        created_by=user.id,
        generated_field_ids=[str(f.id) for f in fields],
        product_count=len(by_product),
        status=JobStatus.PENDING,
    )
    db.add(job)
    for f in fields:
        f.status = FieldStatus.READY_FOR_SHOPIFY
    await log_activity(db, "shopify_push_created", user_id=user.id,
                       user_email=user.email, entity_type="shopify_update_job",
                       entity_id=job.id, detail=summary)
    await db.commit()
    from app.workers.tasks.shopify_push import run_update_job
    dispatch(run_update_job, str(job.id))
    return {"update_job_id": str(job.id), **summary}


def _row(job: ShopifyUpdateJob) -> dict:
    return {
        "id": str(job.id),
        "store_id": str(job.store_id),
        "status": job.status,
        "product_count": job.product_count,
        "completed_count": job.completed_count,
        "failed_count": job.failed_count,
        "results": job.results or [],
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


@router.get("/push-jobs", dependencies=[require_permission("products.read")])
async def list_push_jobs(db: DB, page: Page):
    total = (await db.execute(
        select(func.count()).select_from(ShopifyUpdateJob))).scalar() or 0
    jobs = (await db.scalars(
        select(ShopifyUpdateJob).order_by(ShopifyUpdateJob.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_row(j) for j in jobs], total, page)


@router.get("/push-jobs/{job_id}", dependencies=[require_permission("products.read")])
async def get_push_job(job_id: uuid.UUID, db: DB):
    job = await db.get(ShopifyUpdateJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return _row(job)
