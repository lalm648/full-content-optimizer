"""AI generation workers (spec §9–10).

Design invariants:
- A product is never generated twice for the same job: the job item row is the
  unit of work and `persist_drafts` checks idempotency keys before insert, so
  Celery redeliveries (acks_late) and provider fallbacks are harmless.
- Pause: items see the paused job and put themselves back to PENDING without
  consuming a retry; resume re-enqueues PENDING items.
- Cancel: remaining items mark themselves SKIPPED.
- Retries: exponential backoff for retryable provider errors; exhausted items
  land in DEAD_LETTER with the error preserved.
"""
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.ai import PromptTemplate
from app.models.enums import FieldStatus, JobItemStatus, JobStatus
from app.models.generation import GenerationJob, GenerationJobItem, QueueEvent
from app.models.product import Product
from app.services.ai.base import AIProviderError
from app.services.ai.generate import (
    GenerationBlockedError,
    compute_input_hash,
    generate_for_product,
    resolve_model_chain,
)
from app.services.ai.generate import persist_drafts
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

MAX_ITEM_RETRIES = 4


def _event(db, job_id, event: str, item_id=None, detail=None, worker="") -> None:
    db.add(QueueEvent(job_id=job_id, job_item_id=item_id, queue_name="generation",
                      event=event, detail=detail, worker_name=worker))


@celery_app.task(bind=True, name="app.workers.tasks.generation.dispatch_generation_job")
def dispatch_generation_job(self, job_id: str) -> dict:
    """Fan a job out into per-product item tasks. Safe to call repeatedly —
    only PENDING items get (re-)enqueued."""
    with worker_session() as db:
        job = db.get(GenerationJob, job_id)
        if job is None:
            return {"error": "job not found"}
        if job.status in (JobStatus.CANCELLED, JobStatus.COMPLETED):
            return {"status": job.status}
        job.status = JobStatus.RUNNING
        job.started_at = job.started_at or datetime.now(UTC)
        job.worker_name = self.request.hostname or ""
        _event(db, job.id, "dispatched", worker=self.request.hostname or "")
        db.commit()

        item_ids = db.scalars(
            select(GenerationJobItem.id).where(
                GenerationJobItem.job_id == job.id,
                GenerationJobItem.status == JobItemStatus.PENDING,
            )
        ).all()

    from app.workers.dispatch import dispatch_many
    dispatch_many(generate_job_item, [(job_id, str(item_id)) for item_id in item_ids])
    return {"enqueued": len(item_ids)}


@celery_app.task(bind=True, max_retries=MAX_ITEM_RETRIES,
                 name="app.workers.tasks.generation.generate_job_item")
def generate_job_item(self, job_id: str, item_id: str) -> dict:
    with worker_session() as db:
        job = db.get(GenerationJob, job_id)
        item = db.get(GenerationJobItem, item_id)
        if job is None or item is None:
            return {"error": "not found"}

        # Idempotency: a redelivered message for a finished item is a no-op.
        if item.status in (JobItemStatus.COMPLETED, JobItemStatus.SKIPPED,
                           JobItemStatus.DEAD_LETTER):
            return {"status": item.status}

        if job.status == JobStatus.CANCELLED:
            item.status = JobItemStatus.SKIPPED
            _bump(db, job.id, "skipped_count")
            _event(db, job.id, "item_skipped_cancelled", item.id)
            _maybe_finalize(db, job.id)
            return {"status": "skipped"}

        if job.status == JobStatus.PAUSED:
            item.status = JobItemStatus.PENDING  # resume will re-enqueue
            _event(db, job.id, "item_deferred_paused", item.id)
            return {"status": "deferred"}

        product = db.get(Product, item.product_id)
        if product is None or product.is_deleted:
            item.status = JobItemStatus.SKIPPED
            item.error_message = "product missing or deleted"
            _bump(db, job.id, "skipped_count")
            _maybe_finalize(db, job.id)
            return {"status": "skipped"}

        item.status = JobItemStatus.PROCESSING
        item.started_at = datetime.now(UTC)
        item.celery_task_id = self.request.id
        db.commit()

        fields = list(job.fields or [])
        options = dict(job.options or {})
        template = db.get(PromptTemplate, job.prompt_template_id) if job.prompt_template_id else None
        chain = resolve_model_chain(db, job.ai_model_id)

        taken_handles: set[str] | None = None
        if "handle" in fields:
            handle_rows = db.execute(
                select(Product.handle).where(
                    Product.handle.isnot(None), Product.id != product.id,
                    Product.store_id == product.store_id,
                )
            ).all()
            taken_handles = {h[0] for h in handle_rows}

        input_hash = compute_input_hash(product, fields, options)

        try:
            outcome = generate_for_product(
                db, product, fields, options, chain, template, taken_handles
            )
        except GenerationBlockedError as exc:
            # Output kept failing guardrails → manual review, not a retry storm
            item.status = JobItemStatus.FAILED
            item.error_code = "guardrails_rejected"
            item.error_message = str(exc)[:2000]
            item.completed_at = datetime.now(UTC)
            product.content_status = FieldStatus.NEEDS_REVIEW
            _bump(db, job.id, "failed_count")
            _event(db, job.id, "item_guardrails_rejected", item.id,
                   {"errors": exc.errors[:5]})
            _maybe_finalize(db, job.id)
            return {"status": "failed", "reason": "guardrails"}
        except AIProviderError as exc:
            item.retry_count = self.request.retries + 1
            if exc.retryable and self.request.retries < MAX_ITEM_RETRIES:
                item.status = JobItemStatus.PENDING
                item.error_message = str(exc)[:2000]
                item.error_code = exc.code
                _event(db, job.id, "item_retrying", item.id,
                       {"error": str(exc)[:300], "retry": self.request.retries + 1})
                db.commit()
                raise self.retry(exc=exc, countdown=min(600, 15 * 2 ** self.request.retries))
            item.status = JobItemStatus.DEAD_LETTER
            item.error_code = exc.code
            item.error_message = str(exc)[:2000]
            item.completed_at = datetime.now(UTC)
            _bump(db, job.id, "failed_count")
            _event(db, job.id, "item_dead_letter", item.id, {"error": str(exc)[:300]})
            _maybe_finalize(db, job.id)
            return {"status": "dead_letter"}

        drafts = persist_drafts(
            db, product, outcome, job.id, item.id, input_hash, template, options,
        )
        product.content_status = FieldStatus.NEEDS_REVIEW
        item.status = JobItemStatus.COMPLETED
        item.completed_at = datetime.now(UTC)
        _bump(db, job.id, "completed_count", tokens=outcome.completion.total_tokens)
        _event(db, job.id, "item_completed", item.id,
               {"fields": list(outcome.values.keys()), "model": outcome.model.name,
                "corrections": outcome.correction_rounds})
        _maybe_finalize(db, job.id)
        return {"status": "completed", "drafts": len(drafts)}


def _bump(db, job_id, counter: str, tokens: int = 0) -> None:
    values = {counter: getattr(GenerationJob, counter) + 1}
    if tokens:
        values["tokens_used"] = GenerationJob.tokens_used + tokens
    db.execute(update(GenerationJob).where(GenerationJob.id == job_id).values(**values))


def _maybe_finalize(db, job_id) -> None:
    db.commit()
    job = db.get(GenerationJob, job_id)
    if job is None or job.status in (JobStatus.CANCELLED, JobStatus.COMPLETED,
                                     JobStatus.COMPLETED_WITH_ERRORS):
        return
    remaining = db.scalar(
        select(func.count()).select_from(GenerationJobItem).where(
            GenerationJobItem.job_id == job_id,
            GenerationJobItem.status.in_(
                [JobItemStatus.PENDING, JobItemStatus.PROCESSING]
            ),
        )
    )
    if remaining == 0:
        job.status = (
            JobStatus.COMPLETED_WITH_ERRORS if job.failed_count else JobStatus.COMPLETED
        )
        job.completed_at = datetime.now(UTC)
        _event(db, job.id, "job_completed",
               detail={"completed": job.completed_count, "failed": job.failed_count,
                       "skipped": job.skipped_count})
        db.commit()


@celery_app.task(name="app.workers.tasks.generation.retry_failed_items")
def retry_failed_items(job_id: str, item_ids: list[str] | None = None) -> dict:
    """Requeue failed/dead-letter items (all, or a selected subset)."""
    with worker_session() as db:
        job = db.get(GenerationJob, job_id)
        if job is None:
            return {"error": "job not found"}
        q = select(GenerationJobItem).where(
            GenerationJobItem.job_id == job.id,
            GenerationJobItem.status.in_([JobItemStatus.FAILED, JobItemStatus.DEAD_LETTER]),
        )
        if item_ids:
            q = q.where(GenerationJobItem.id.in_([uuid.UUID(i) for i in item_ids]))
        items = db.scalars(q).all()
        for item in items:
            was_failed = item.status in (JobItemStatus.FAILED, JobItemStatus.DEAD_LETTER)
            item.status = JobItemStatus.PENDING
            item.error_message = None
            item.error_code = None
            item.retry_count = 0
            if was_failed:
                db.execute(update(GenerationJob).where(GenerationJob.id == job.id)
                           .values(failed_count=func.greatest(GenerationJob.failed_count - 1, 0)))
        job.status = JobStatus.RUNNING
        job.completed_at = None
        ids = [str(i.id) for i in items]
        db.commit()
    from app.workers.dispatch import dispatch_many
    dispatch_many(generate_job_item, [(job_id, item_id) for item_id in ids])
    return {"requeued": len(ids)}
