"""Audit-trail writer used by API handlers and workers alike."""
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.misc import ActivityLog


def _build(
    action: str,
    *,
    user_id: uuid.UUID | None = None,
    user_email: str | None = None,
    entity_type: str | None = None,
    entity_id: Any = None,
    product_id: uuid.UUID | None = None,
    batch_id: str | None = None,
    field_name: str | None = None,
    original_value: str | None = None,
    new_value: str | None = None,
    source: str = "api",
    approval_state: str | None = None,
    sync_result: str | None = None,
    detail: dict | None = None,
    ip_address: str | None = None,
) -> ActivityLog:
    def clip(v: str | None) -> str | None:
        return v if v is None or len(v) <= 20_000 else v[:20_000] + "…[truncated]"

    return ActivityLog(
        user_id=user_id,
        user_email=user_email,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        product_id=product_id,
        batch_id=batch_id,
        field_name=field_name,
        original_value=clip(original_value),
        new_value=clip(new_value),
        source=source,
        approval_state=approval_state,
        sync_result=sync_result,
        detail=detail,
        ip_address=ip_address,
    )


async def log_activity(db: AsyncSession, action: str, **kwargs: Any) -> None:
    db.add(_build(action, **kwargs))


def log_activity_sync(db: Session, action: str, **kwargs: Any) -> None:
    kwargs.setdefault("source", "worker")
    db.add(_build(action, **kwargs))
