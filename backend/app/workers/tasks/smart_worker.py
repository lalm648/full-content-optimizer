"""Smart AI Intelligence Worker (spec §21).

Audit-Only mode: scan + record findings as audit issues / notifications.
Auto-Draft mode: additionally create a generation job whose output lands in
the review queue. Never pushes to Shopify unless an admin enabled a scoped
auto-publish rule — and even then only fields listed on that rule.
"""
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, exists, func, or_, select

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.audit import AuditIssue
from app.models.enums import FieldStatus, JobItemStatus, JobStatus, SmartWorkerMode
from app.models.generation import GeneratedField, GenerationJob, GenerationJobItem
from app.models.misc import Notification
from app.models.product import Product, ProductImage
from app.models.smart_worker import SmartWorkerRule, SmartWorkerRun
from app.services.activity import log_activity_sync
from app.workers.celery_app import celery_app
from app.workers.dispatch import dispatch

logger = get_logger(__name__)

SCHEDULE_SECONDS = {"hourly": 3600, "daily": 86400, "weekly": 604800}

CHECK_TO_FIELDS = {
    "missing_description": ["description"],
    "missing_seo": ["seo_title", "meta_description"],
    "missing_alt_text": ["image_alt_text"],
    "weak_title": ["title"],
    "weak_handle": ["handle"],
    "low_score": ["title", "description", "seo_title", "meta_description"],
}


@celery_app.task(name="app.workers.tasks.smart_worker.run_due_rules")
def run_due_rules() -> dict:
    fired = []
    with worker_session() as db:
        rules = db.scalars(
            select(SmartWorkerRule).where(
                SmartWorkerRule.is_active.is_(True),
                SmartWorkerRule.schedule != "manual",
            )
        ).all()
        now = datetime.now(UTC)
        for rule in rules:
            interval = SCHEDULE_SECONDS.get(rule.schedule)
            if interval is None:
                continue
            if rule.last_run_at is None or (now - rule.last_run_at).total_seconds() >= interval:
                dispatch(run_smart_worker_rule, str(rule.id))
                fired.append(str(rule.id))
    return {"fired": fired}


@celery_app.task(bind=True, max_retries=1,
                 name="app.workers.tasks.smart_worker.run_smart_worker_rule")
def run_smart_worker_rule(self, rule_id: str) -> dict:
    started = datetime.now(UTC)
    with worker_session() as db:
        rule = db.get(SmartWorkerRule, rule_id)
        if rule is None:
            return {"error": "rule not found"}
        run = SmartWorkerRun(rule_id=rule.id, status="running", started_at=started)
        db.add(run)
        rule.last_run_at = started
        db.commit()

        try:
            findings: dict[str, int] = {}
            flagged: dict[uuid.UUID, set[str]] = {}

            base = [Product.is_deleted.is_(False)]
            if rule.store_id:
                base.append(Product.store_id == rule.store_id)
            total_scanned = db.scalar(
                select(func.count()).select_from(Product).where(*base)
            ) or 0

            def collect(check: str, condition) -> None:
                ids = db.scalars(select(Product.id).where(*base, condition).limit(50_000)).all()
                findings[check] = len(ids)
                for pid in ids:
                    flagged.setdefault(pid, set()).add(check)

            checks = set(rule.checks or [])
            if "missing_description" in checks:
                collect("missing_description",
                        or_(Product.body_html.is_(None), func.length(Product.body_html) < 20))
            if "missing_seo" in checks:
                collect("missing_seo",
                        or_(Product.seo_title.is_(None), Product.seo_description.is_(None)))
            if "missing_alt_text" in checks:
                collect("missing_alt_text", exists(
                    select(ProductImage.id).where(
                        ProductImage.product_id == Product.id,
                        or_(ProductImage.alt_text.is_(None), ProductImage.alt_text == ""),
                    )
                ))
            if "weak_title" in checks:
                collect("weak_title",
                        or_(Product.title.is_(None), func.length(Product.title) < 15))
            if "weak_handle" in checks:
                collect("weak_handle",
                        or_(Product.handle.is_(None), func.length(Product.handle) < 4))
            if "low_score" in checks and rule.min_score_threshold is not None:
                collect("low_score", and_(Product.content_score.isnot(None),
                                          Product.content_score < rule.min_score_threshold))
            if "missing_category" in checks:
                collect("missing_category",
                        or_(Product.category.is_(None), Product.category == ""))
            if "stale_products" in checks and rule.stale_days:
                cutoff = datetime.now(UTC) - timedelta(days=rule.stale_days)
                collect("stale_products", Product.updated_at < cutoff)
            if "failed_shopify_updates" in checks:
                collect("failed_shopify_updates", exists(
                    select(GeneratedField.id).where(
                        GeneratedField.product_id == Product.id,
                        GeneratedField.status == FieldStatus.SHOPIFY_UPDATE_FAILED,
                    )
                ))

            run.products_scanned = total_scanned
            run.issues_found = sum(findings.values())
            run.findings = findings

            drafts_planned = 0
            if rule.mode == SmartWorkerMode.AUTO_DRAFT and flagged:
                fields_conf = set(rule.fields_to_generate or [])
                # Skip products that already have unreviewed drafts — the smart
                # worker must not pile duplicate drafts into the review queue.
                pending_ids = set(db.scalars(
                    select(GeneratedField.product_id).where(
                        GeneratedField.product_id.in_(list(flagged)),
                        GeneratedField.status.in_([
                            FieldStatus.GENERATED_DRAFT, FieldStatus.NEEDS_REVIEW,
                        ]),
                    )
                ).all())
                candidates = []
                for pid, product_checks in flagged.items():
                    if pid in pending_ids:
                        continue
                    wanted = set()
                    for check in product_checks:
                        wanted.update(CHECK_TO_FIELDS.get(check, []))
                    if fields_conf:
                        wanted &= fields_conf
                    if wanted:
                        candidates.append(pid)
                    if len(candidates) >= rule.max_drafts_per_run:
                        break

                if candidates:
                    fields = sorted(fields_conf) if fields_conf else \
                        ["title", "description", "seo_title", "meta_description"]
                    job = GenerationJob(
                        batch_id=f"smart-{run.id.hex[:12]}",
                        store_id=rule.store_id,
                        fields=fields,
                        options={"source": "smart_worker", "rule_id": str(rule.id)},
                        ai_model_id=rule.ai_model_id,
                        status=JobStatus.PENDING,
                        product_count=len(candidates),
                    )
                    db.add(job)
                    db.flush()
                    for pid in candidates:
                        db.add(GenerationJobItem(
                            job_id=job.id, product_id=pid,
                            status=JobItemStatus.PENDING,
                        ))
                    run.generation_job_id = job.id
                    drafts_planned = len(candidates)
                    db.commit()
                    from app.workers.tasks.generation import dispatch_generation_job
                    dispatch(dispatch_generation_job, str(job.id))

            run.drafts_generated = drafts_planned
            run.status = "completed"
            run.completed_at = datetime.now(UTC)
            run.duration_seconds = (run.completed_at - started).total_seconds()

            for user_id in rule.notify_user_ids or []:
                db.add(Notification(
                    user_id=uuid.UUID(user_id),
                    kind="smart_worker_run",
                    title=f"Smart AI Worker: {run.issues_found} issues found",
                    body=(f"Rule '{rule.name}' scanned {total_scanned} products, "
                          f"found {run.issues_found} issues"
                          + (f", queued {drafts_planned} drafts for review."
                             if drafts_planned else ".")),
                    link="/smart-worker",
                    detail=findings,
                ))
            log_activity_sync(db, "smart_worker_run_completed", source="smart_worker",
                              entity_type="smart_worker_run", entity_id=run.id,
                              detail={"findings": findings, "drafts": drafts_planned})
            db.commit()
            return {"scanned": total_scanned, "issues": run.issues_found,
                    "drafts": drafts_planned}
        except Exception as exc:
            logger.exception("smart_worker_run_failed", rule_id=rule_id)
            run.status = "failed"
            run.errors = [str(exc)[:1000]]
            run.completed_at = datetime.now(UTC)
            db.commit()
            raise
