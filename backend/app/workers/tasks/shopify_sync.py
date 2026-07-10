"""Shopify synchronization workers: bulk full sync, polling, incremental."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.enums import SyncStatus
from app.models.store import ShopifyConnection
from app.services.activity import log_activity_sync
from app.services.shopify.client import ShopifyAuthError, ShopifyError
from app.services.shopify.sync import (
    incremental_sync,
    ingest_bulk_jsonl,
    poll_bulk_operation,
    start_bulk_sync,
)
from app.workers.celery_app import celery_app
from app.workers.dispatch import dispatch

logger = get_logger(__name__)


@celery_app.task(bind=True, max_retries=3,
                 name="app.workers.tasks.shopify_sync.start_full_sync")
def start_full_sync(self, connection_id: str) -> dict:
    with worker_session() as db:
        connection = db.get(ShopifyConnection, connection_id)
        if connection is None:
            return {"error": "connection not found"}
        try:
            gid = start_bulk_sync(db, connection)
        except ShopifyAuthError as exc:
            connection.sync_status = SyncStatus.FAILED
            connection.sync_error = str(exc)
            connection.is_connected = False
            return {"error": str(exc)}
        except ShopifyError as exc:
            connection.sync_status = SyncStatus.FAILED
            connection.sync_error = str(exc)
            if exc.retryable:
                raise self.retry(exc=exc, countdown=60)
            return {"error": str(exc)}
        log_activity_sync(db, "shopify_full_sync_started",
                          entity_type="shopify_connection", entity_id=connection.id,
                          detail={"bulk_operation": gid})
        return {"bulk_operation": gid}


@celery_app.task(name="app.workers.tasks.shopify_sync.poll_pending_bulk_operations")
def poll_pending_bulk_operations() -> dict:
    """Beat task: check running bulk operations, ingest completed ones."""
    processed = []
    with worker_session() as db:
        connections = db.scalars(
            select(ShopifyConnection).where(
                ShopifyConnection.current_bulk_operation_gid.isnot(None)
            )
        ).all()
        for connection in connections:
            try:
                op = poll_bulk_operation(connection)
            except ShopifyError as exc:
                logger.warning("bulk_poll_failed", connection=str(connection.id),
                               error=str(exc))
                continue
            status = op.get("status")
            if status == "COMPLETED":
                url = op.get("url")
                if url:
                    count = ingest_bulk_jsonl(db, connection, url)
                    log_activity_sync(
                        db, "shopify_full_sync_completed",
                        entity_type="shopify_connection", entity_id=connection.id,
                        detail={"products": count},
                    )
                    processed.append({"connection": str(connection.id), "products": count})
                    # Audit newly synced store content
                    from app.workers.tasks.audits import audit_store
                    dispatch(audit_store, str(connection.store_id))
                else:  # empty store
                    connection.sync_status = SyncStatus.SYNCED
                    connection.current_bulk_operation_gid = None
                    connection.last_full_sync_at = datetime.now(UTC)
            elif status in ("FAILED", "CANCELED", "EXPIRED"):
                connection.sync_status = SyncStatus.FAILED
                connection.sync_error = f"bulk operation {status}: {op.get('errorCode')}"
                connection.current_bulk_operation_gid = None
    return {"processed": processed}


@celery_app.task(bind=True, max_retries=3,
                 name="app.workers.tasks.shopify_sync.run_incremental_sync")
def run_incremental_sync(self, connection_id: str) -> dict:
    with worker_session() as db:
        connection = db.get(ShopifyConnection, connection_id)
        if connection is None:
            return {"error": "connection not found"}
        since = (
            connection.last_incremental_sync_at
            or connection.last_full_sync_at
            or datetime.now(UTC) - timedelta(days=30)
        )
        try:
            count = incremental_sync(db, connection, since)
        except ShopifyAuthError as exc:
            connection.is_connected = False
            connection.sync_error = str(exc)
            return {"error": str(exc)}
        except ShopifyError as exc:
            if exc.retryable:
                raise self.retry(exc=exc, countdown=90)
            connection.sync_error = str(exc)
            return {"error": str(exc)}
        log_activity_sync(db, "shopify_incremental_sync",
                          entity_type="shopify_connection", entity_id=connection.id,
                          detail={"products": count, "since": since.isoformat()})
        return {"products": count}


@celery_app.task(name="app.workers.tasks.shopify_sync.run_scheduled_syncs")
def run_scheduled_syncs() -> dict:
    """Beat task: fire incremental syncs for connections on a schedule."""
    fired = 0
    with worker_session() as db:
        connections = db.scalars(
            select(ShopifyConnection).where(
                ShopifyConnection.is_connected.is_(True),
                ShopifyConnection.scheduled_sync_cron.isnot(None),
                ShopifyConnection.sync_status != SyncStatus.SYNCING,
            )
        ).all()
        now = datetime.now(UTC)
        for connection in connections:
            interval = {"hourly": 3600, "daily": 86400, "weekly": 604800}.get(
                connection.scheduled_sync_cron or "", None
            )
            if interval is None:
                continue
            last = connection.last_incremental_sync_at or connection.last_full_sync_at
            if last is None or (now - last).total_seconds() >= interval:
                dispatch(run_incremental_sync, str(connection.id))
                fired += 1
    return {"fired": fired}
