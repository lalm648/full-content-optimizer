"""Dashboard metrics + reports (spec §23). Heavy aggregates come from the
Redis cache maintained by the maintenance worker; charts query live tables."""
import json
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import DB, get_redis, require_permission
from app.models.enums import FieldStatus, JobItemStatus, JobStatus
from app.models.generation import ApprovalRecord, GeneratedField, GenerationJob, GenerationJobItem
from app.models.misc import ActivityLog
from app.models.product import Product

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/dashboard", dependencies=[require_permission("products.read")])
async def dashboard(db: DB):
    r = get_redis()
    cached = await r.get("dashboard:metrics")
    if cached:
        metrics = json.loads(cached)
    else:
        # Cold start fallback: compute the cheap subset inline
        total = (await db.execute(
            select(func.count()).select_from(Product)
            .where(Product.is_deleted.is_(False)))).scalar() or 0
        metrics = {"total_products": total, "computed_at": None}

    active_jobs = (await db.scalars(
        select(GenerationJob).where(GenerationJob.status.in_(
            [JobStatus.RUNNING, JobStatus.PENDING, JobStatus.PAUSED]))
        .order_by(GenerationJob.created_at.desc()).limit(10)
    )).all()
    metrics["running_jobs"] = [
        {"id": str(j.id), "batch_id": j.batch_id, "status": j.status,
         "product_count": j.product_count, "completed_count": j.completed_count,
         "failed_count": j.failed_count}
        for j in active_jobs
    ]
    return metrics


@router.get("/charts/generation-by-day", dependencies=[require_permission("reports.read")])
async def generation_by_day(db: DB, days: int = 30):
    since = datetime.now(UTC) - timedelta(days=min(days, 365))
    rows = (await db.execute(
        select(func.date_trunc("day", GeneratedField.created_at).label("day"),
               func.count())
        .where(GeneratedField.created_at >= since)
        .group_by("day").order_by("day")
    )).all()
    return [{"day": d.isoformat(), "generated": n} for d, n in rows]


@router.get("/charts/approval-rate", dependencies=[require_permission("reports.read")])
async def approval_rate(db: DB, days: int = 30):
    since = datetime.now(UTC) - timedelta(days=min(days, 365))
    rows = (await db.execute(
        select(func.date_trunc("day", ApprovalRecord.created_at).label("day"),
               ApprovalRecord.action, func.count())
        .where(ApprovalRecord.created_at >= since,
               ApprovalRecord.action.in_(["approved", "rejected"]))
        .group_by("day", ApprovalRecord.action).order_by("day")
    )).all()
    by_day: dict = {}
    for day, action, count in rows:
        by_day.setdefault(day.isoformat(), {"approved": 0, "rejected": 0})[action] = count
    return [{"day": day, **counts} for day, counts in sorted(by_day.items())]


@router.get("/charts/score-distribution", dependencies=[require_permission("reports.read")])
async def score_distribution(db: DB):
    buckets = []
    for lo, hi in ((0, 20), (20, 40), (40, 60), (60, 80), (80, 101)):
        count = (await db.execute(
            select(func.count()).select_from(Product).where(
                Product.is_deleted.is_(False),
                Product.content_score >= lo, Product.content_score < hi)
        )).scalar() or 0
        buckets.append({"bucket": f"{lo}-{min(hi, 100)}", "count": count})
    unscored = (await db.execute(
        select(func.count()).select_from(Product).where(
            Product.is_deleted.is_(False), Product.content_score.is_(None))
    )).scalar() or 0
    return {"buckets": buckets, "unscored": unscored}


@router.get("/charts/shopify-success", dependencies=[require_permission("reports.read")])
async def shopify_success(db: DB, days: int = 30):
    since = datetime.now(UTC) - timedelta(days=min(days, 365))
    rows = (await db.execute(
        select(func.date_trunc("day", ActivityLog.created_at).label("day"),
               ActivityLog.sync_result, func.count())
        .where(ActivityLog.action == "shopify_field_pushed",
               ActivityLog.created_at >= since)
        .group_by("day", ActivityLog.sync_result).order_by("day")
    )).all()
    by_day: dict = {}
    for day, result, count in rows:
        entry = by_day.setdefault(day.isoformat(), {"success": 0, "failed": 0})
        entry["success" if result == "success" else "failed"] += count
    return [{"day": day, **counts} for day, counts in sorted(by_day.items())]


@router.get("/charts/worker-throughput", dependencies=[require_permission("reports.read")])
async def worker_throughput(db: DB, hours: int = 24):
    since = datetime.now(UTC) - timedelta(hours=min(hours, 24 * 14))
    rows = (await db.execute(
        select(func.date_trunc("hour", GenerationJobItem.completed_at).label("hour"),
               GenerationJobItem.status, func.count())
        .where(GenerationJobItem.completed_at >= since)
        .group_by("hour", GenerationJobItem.status).order_by("hour")
    )).all()
    by_hour: dict = {}
    for hour, item_status, count in rows:
        entry = by_hour.setdefault(hour.isoformat(), {"completed": 0, "failed": 0})
        if item_status == JobItemStatus.COMPLETED:
            entry["completed"] += count
        else:
            entry["failed"] += count
    return [{"hour": hour, **counts} for hour, counts in sorted(by_hour.items())]


@router.get("/charts/ai-usage", dependencies=[require_permission("reports.read")])
async def ai_usage(db: DB, days: int = 30):
    since = datetime.now(UTC) - timedelta(days=min(days, 365))
    rows = (await db.execute(
        select(GeneratedField.model_name, func.count(),
               func.coalesce(func.sum(GeneratedField.tokens_used), 0))
        .where(GeneratedField.created_at >= since)
        .group_by(GeneratedField.model_name)
        .order_by(func.count().desc())
    )).all()
    return [{"model": m or "unknown", "generations": n, "tokens": int(t)}
            for m, n, t in rows]
