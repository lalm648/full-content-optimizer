"""Duplicate-detection worker."""
import uuid

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.duplicates import DuplicateGroup
from app.services.activity import log_activity_sync
from app.services.duplicates import build_merge_suggestion, scan_duplicates
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(bind=True, max_retries=2,
                 name="app.workers.tasks.duplicates.scan_store_duplicates")
def scan_store_duplicates(self, store_id: str | None = None) -> dict:
    with worker_session() as db:
        stats = scan_duplicates(db, uuid.UUID(store_id) if store_id else None)
        log_activity_sync(db, "duplicate_scan_completed",
                          entity_type="store", entity_id=store_id, detail=stats)
        return stats


@celery_app.task(name="app.workers.tasks.duplicates.prepare_merge_suggestion")
def prepare_merge_suggestion(group_id: str) -> dict:
    with worker_session() as db:
        group = db.get(DuplicateGroup, group_id)
        if group is None:
            return {"error": "group not found"}
        suggestion = build_merge_suggestion(db, group)
        return {"suggestion_id": str(suggestion.id)}
