"""Settings, activity logs, notifications, queue/worker introspection."""
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import JobItemStatus
from app.models.generation import GenerationJobItem
from app.models.misc import ActivityLog, Notification, SystemSetting
from app.services.activity import log_activity

router = APIRouter(prefix="/api/system", tags=["system"])


# ── Settings ─────────────────────────────────────────────────────────────────

@router.get("/settings", dependencies=[require_permission("settings.manage")])
async def list_settings(db: DB):
    settings_rows = (await db.scalars(
        select(SystemSetting).order_by(SystemSetting.key))).all()
    return [
        {"key": s.key, "value": s.value, "description": s.description,
         "updated_at": s.updated_at.isoformat()}
        for s in settings_rows
    ]


class SettingUpdate(BaseModel):
    value: dict


@router.put("/settings/{key}", dependencies=[require_permission("settings.manage")])
async def upsert_setting(key: str, body: SettingUpdate, db: DB, user: CurrentUser):
    setting = (await db.scalars(
        select(SystemSetting).where(SystemSetting.key == key))).first()
    old = setting.value if setting else None
    if setting is None:
        setting = SystemSetting(key=key, value=body.value, updated_by=user.id)
        db.add(setting)
    else:
        setting.value = body.value
        setting.updated_by = user.id
    await log_activity(db, "setting_updated", user_id=user.id, user_email=user.email,
                       entity_type="system_setting", entity_id=key,
                       original_value=str(old), new_value=str(body.value))
    await db.commit()
    return {"key": key, "value": setting.value}


# ── Activity logs ────────────────────────────────────────────────────────────

@router.get("/activity", dependencies=[require_permission("logs.read")])
async def list_activity(
    db: DB, page: Page,
    action: str | None = None,
    entity_type: str | None = None,
    user_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    source: Annotated[str | None, Query()] = None,
):
    clauses = []
    if action:
        clauses.append(ActivityLog.action == action)
    if entity_type:
        clauses.append(ActivityLog.entity_type == entity_type)
    if user_id:
        clauses.append(ActivityLog.user_id == user_id)
    if product_id:
        clauses.append(ActivityLog.product_id == product_id)
    if source:
        clauses.append(ActivityLog.source == source)
    total = (await db.execute(
        select(func.count()).select_from(ActivityLog).where(*clauses))).scalar() or 0
    logs = (await db.scalars(
        select(ActivityLog).where(*clauses)
        .order_by(ActivityLog.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([
        {"id": str(l.id), "action": l.action, "user_email": l.user_email,
         "entity_type": l.entity_type, "entity_id": l.entity_id,
         "product_id": str(l.product_id) if l.product_id else None,
         "batch_id": l.batch_id, "field_name": l.field_name,
         "original_value": l.original_value, "new_value": l.new_value,
         "source": l.source, "approval_state": l.approval_state,
         "sync_result": l.sync_result, "detail": l.detail,
         "created_at": l.created_at.isoformat()}
        for l in logs
    ], total, page)


# ── Notifications ────────────────────────────────────────────────────────────

@router.get("/notifications")
async def list_notifications(db: DB, user: CurrentUser, unread_only: bool = False):
    clauses = [Notification.user_id == user.id]
    if unread_only:
        clauses.append(Notification.is_read.is_(False))
    notifications = (await db.scalars(
        select(Notification).where(*clauses)
        .order_by(Notification.created_at.desc()).limit(100)
    )).all()
    return [
        {"id": str(n.id), "kind": n.kind, "title": n.title, "body": n.body,
         "link": n.link, "is_read": n.is_read,
         "created_at": n.created_at.isoformat()}
        for n in notifications
    ]


@router.post("/notifications/mark-read", status_code=204)
async def mark_read(db: DB, user: CurrentUser, ids: list[uuid.UUID] | None = None):
    clauses = [Notification.user_id == user.id]
    if ids:
        clauses.append(Notification.id.in_(ids))
    notifications = (await db.scalars(select(Notification).where(*clauses))).all()
    for n in notifications:
        n.is_read = True
    await db.commit()


# ── Queue / worker introspection ─────────────────────────────────────────────

@router.get("/queues", dependencies=[require_permission("products.read")])
async def queue_status(db: DB):
    """Live queue depths (Celery inspect) + DB-side item counts."""
    from app.workers.celery_app import celery_app

    item_counts = dict((await db.execute(
        select(GenerationJobItem.status, func.count())
        .where(GenerationJobItem.status.in_(
            [JobItemStatus.PENDING, JobItemStatus.PROCESSING,
             JobItemStatus.FAILED, JobItemStatus.DEAD_LETTER]))
        .group_by(GenerationJobItem.status)
    )).all())

    workers = []
    try:
        import anyio

        def inspect():
            insp = celery_app.control.inspect(timeout=2.0)
            return insp.active() or {}, insp.stats() or {}

        active, stats = await anyio.to_thread.run_sync(inspect)
        for name, tasks in active.items():
            worker_stats = stats.get(name, {})
            workers.append({
                "name": name,
                "active_tasks": len(tasks),
                "processed": (worker_stats.get("total") or {}),
                "pool_size": (worker_stats.get("pool") or {}).get("max-concurrency"),
            })
    except Exception:
        pass  # broker briefly unavailable — report DB counts only

    return {
        "items": {
            "pending": item_counts.get(JobItemStatus.PENDING, 0),
            "processing": item_counts.get(JobItemStatus.PROCESSING, 0),
            "failed": item_counts.get(JobItemStatus.FAILED, 0),
            "dead_letter": item_counts.get(JobItemStatus.DEAD_LETTER, 0),
        },
        "workers": workers,
        "workers_online": len(workers),
    }
