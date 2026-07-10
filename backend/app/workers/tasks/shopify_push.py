"""Push approved content to Shopify (spec §19)."""
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.enums import FieldStatus, JobStatus
from app.models.generation import GeneratedField
from app.models.jobs import ShopifyUpdateJob
from app.models.product import Product
from app.models.store import ShopifyConnection
from app.services.shopify.client import ShopifyAuthError
from app.services.shopify.push import push_product_fields
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(bind=True, max_retries=2,
                 name="app.workers.tasks.shopify_push.run_update_job")
def run_update_job(self, update_job_id: str) -> dict:
    with worker_session() as db:
        job = db.get(ShopifyUpdateJob, update_job_id)
        if job is None:
            return {"error": "job not found"}
        connection = db.scalars(
            select(ShopifyConnection).where(ShopifyConnection.store_id == job.store_id)
        ).first()
        if connection is None or not connection.is_connected:
            job.status = JobStatus.FAILED
            job.error_message = "store has no active Shopify connection"
            return {"error": job.error_message}

        job.status = JobStatus.RUNNING
        job.started_at = datetime.now(UTC)
        job.celery_task_id = self.request.id
        db.commit()

        # Only approved fields ever leave the building.
        fields = db.scalars(
            select(GeneratedField).where(
                GeneratedField.id.in_([uuid.UUID(i) for i in job.generated_field_ids]),
                GeneratedField.status.in_([
                    FieldStatus.APPROVED, FieldStatus.READY_FOR_SHOPIFY,
                    FieldStatus.SHOPIFY_UPDATE_QUEUED,
                ]),
            )
        ).all()

        by_product: dict = defaultdict(list)
        for f in fields:
            by_product[f.product_id].append(f)
        job.product_count = len(by_product)
        db.commit()

        results = list(job.results or [])
        already = {r["product_id"] for r in results}  # resume-safe on retry
        completed = job.completed_count
        failed = job.failed_count

        for product_id, product_fields in by_product.items():
            if str(product_id) in already:
                continue
            product = db.get(Product, product_id)
            if product is None:
                continue
            for f in product_fields:
                f.status = FieldStatus.SHOPIFY_UPDATE_QUEUED
            db.commit()
            try:
                result = push_product_fields(db, connection, product, product_fields)
            except ShopifyAuthError as exc:
                job.status = JobStatus.FAILED
                job.error_message = str(exc)
                connection.is_connected = False
                job.results = results
                db.commit()
                return {"error": str(exc)}
            results.append(result)
            if result["status"] in ("success", "partial"):
                completed += 1
            else:
                failed += 1
            job.completed_count = completed
            job.failed_count = failed
            job.results = results
            db.commit()

        job.status = (
            JobStatus.COMPLETED_WITH_ERRORS if failed else JobStatus.COMPLETED
        )
        job.completed_at = datetime.now(UTC)
        db.commit()
        return {"completed": completed, "failed": failed}
