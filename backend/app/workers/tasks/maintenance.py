"""Housekeeping: provider health, crash recovery, cached dashboard metrics."""
import json
from datetime import UTC, datetime, timedelta

import redis
from sqlalchemy import func, select

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import decrypt_secret
from app.db.session import worker_session
from app.models.ai import AIProvider
from app.models.enums import FieldStatus, JobItemStatus, JobStatus, ProviderHealth
from app.models.generation import GeneratedField, GenerationJob, GenerationJobItem
from app.models.product import Product, ProductImage
from app.services.ai.adapters import build_adapter
from app.workers.celery_app import celery_app
from app.workers.dispatch import dispatch

logger = get_logger(__name__)

STUCK_AFTER = timedelta(minutes=45)


@celery_app.task(name="app.workers.tasks.maintenance.check_ai_provider_health")
def check_ai_provider_health() -> dict:
    results = {}
    with worker_session() as db:
        providers = db.scalars(
            select(AIProvider).where(AIProvider.is_active.is_(True))
        ).all()
        for provider in providers:
            api_key = (decrypt_secret(provider.api_key_encrypted)
                       if provider.api_key_encrypted else None)
            try:
                adapter = build_adapter(provider.kind, provider.base_url, api_key)
                healthy, detail = adapter.health_check()
            except Exception as exc:
                healthy, detail = False, str(exc)[:300]
            from app.services.ai.throttle import in_backoff
            if healthy and in_backoff(str(provider.id)):
                provider.health = ProviderHealth.RATE_LIMITED
            elif healthy:
                provider.health = ProviderHealth.CONNECTED
            else:
                provider.health = ProviderHealth.UNAVAILABLE
            provider.last_health_check = datetime.now(UTC)
            provider.health_detail = detail
            results[provider.name] = provider.health
    return results


@celery_app.task(name="app.workers.tasks.maintenance.recover_interrupted_jobs")
def recover_interrupted_jobs() -> dict:
    """Re-dispatch jobs whose items are stuck (worker died mid-processing).

    acks_late already requeues most lost tasks; this is the belt-and-braces
    sweep for anything that slipped through (e.g. Redis flush)."""
    recovered = []
    with worker_session() as db:
        cutoff = datetime.now(UTC) - STUCK_AFTER
        stuck_items = db.scalars(
            select(GenerationJobItem).where(
                GenerationJobItem.status == JobItemStatus.PROCESSING,
                GenerationJobItem.started_at < cutoff,
            ).limit(500)
        ).all()
        job_ids = set()
        for item in stuck_items:
            item.status = JobItemStatus.PENDING
            item.started_at = None
            job_ids.add(str(item.job_id))
        db.commit()

        # Jobs marked RUNNING with pending items but nothing in flight
        idle_jobs = db.scalars(
            select(GenerationJob).where(
                GenerationJob.status == JobStatus.RUNNING,
                GenerationJob.updated_at < cutoff,
            ).limit(100)
        ).all()
        for job in idle_jobs:
            pending = db.scalar(
                select(func.count()).select_from(GenerationJobItem).where(
                    GenerationJobItem.job_id == job.id,
                    GenerationJobItem.status == JobItemStatus.PENDING,
                )
            )
            if pending:
                job_ids.add(str(job.id))

    from app.workers.tasks.generation import dispatch_generation_job
    for job_id in job_ids:
        dispatch(dispatch_generation_job, job_id)
        recovered.append(job_id)
    return {"recovered_jobs": recovered, "reset_items": len(stuck_items)}


@celery_app.task(name="app.workers.tasks.maintenance.refresh_dashboard_metrics")
def refresh_dashboard_metrics() -> dict:
    """Precompute expensive dashboard aggregates into Redis (spec §23, §26)."""
    with worker_session() as db:
        total = db.scalar(select(func.count()).select_from(Product)
                          .where(Product.is_deleted.is_(False))) or 0

        def count_products(*conditions) -> int:
            return db.scalar(
                select(func.count()).select_from(Product)
                .where(Product.is_deleted.is_(False), *conditions)
            ) or 0

        missing_desc = count_products(
            (Product.body_html.is_(None)) | (func.length(Product.body_html) < 20))
        missing_seo_title = count_products(Product.seo_title.is_(None))
        missing_meta = count_products(Product.seo_description.is_(None))
        missing_alt = db.scalar(
            select(func.count(func.distinct(ProductImage.product_id))).where(
                (ProductImage.alt_text.is_(None)) | (ProductImage.alt_text == ""))
        ) or 0
        awaiting_review = db.scalar(
            select(func.count(func.distinct(GeneratedField.product_id))).where(
                GeneratedField.status.in_([FieldStatus.GENERATED_DRAFT,
                                           FieldStatus.NEEDS_REVIEW]))
        ) or 0
        approved = db.scalar(
            select(func.count(func.distinct(GeneratedField.product_id))).where(
                GeneratedField.status == FieldStatus.APPROVED)
        ) or 0
        pushed = db.scalar(
            select(func.count()).select_from(GeneratedField).where(
                GeneratedField.status == FieldStatus.UPDATED_IN_SHOPIFY)
        ) or 0
        push_failed = db.scalar(
            select(func.count()).select_from(GeneratedField).where(
                GeneratedField.status == FieldStatus.SHOPIFY_UPDATE_FAILED)
        ) or 0
        queue_size = db.scalar(
            select(func.count()).select_from(GenerationJobItem).where(
                GenerationJobItem.status.in_([JobItemStatus.PENDING,
                                              JobItemStatus.PROCESSING]))
        ) or 0
        avg_score = db.scalar(
            select(func.avg(Product.content_score)).where(
                Product.is_deleted.is_(False), Product.content_score.isnot(None))
        )
        active_jobs = db.scalar(
            select(func.count()).select_from(GenerationJob).where(
                GenerationJob.status == JobStatus.RUNNING)
        ) or 0

        # Score distribution buckets for the dashboard chart
        buckets = {}
        for lo, hi in ((0, 20), (20, 40), (40, 60), (60, 80), (80, 101)):
            buckets[f"{lo}-{min(hi, 100)}"] = count_products(
                Product.content_score >= lo, Product.content_score < hi)

        metrics = {
            "total_products": total,
            "complete_products": count_products(Product.content_score >= 80),
            "needs_content": count_products(
                Product.content_status == FieldStatus.NEEDS_CONTENT),
            "missing_descriptions": missing_desc,
            "missing_seo_titles": missing_seo_title,
            "missing_meta_descriptions": missing_meta,
            "missing_alt_text": missing_alt,
            "awaiting_review": awaiting_review,
            "approved_products": approved,
            "shopify_updates_completed": pushed,
            "shopify_updates_failed": push_failed,
            "queue_size": queue_size,
            "active_jobs": active_jobs,
            "average_content_score": round(float(avg_score), 1) if avg_score else None,
            "score_distribution": buckets,
            "computed_at": datetime.now(UTC).isoformat(),
        }
    r = redis.Redis.from_url(settings.redis_url)
    r.setex("dashboard:metrics", 600, json.dumps(metrics))
    return {"ok": True}
