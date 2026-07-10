"""Celery application: queues, routing, reliability settings, beat schedule.

Reliability posture (spec §10, §33):
- acks_late + task_reject_on_worker_lost: a killed worker requeues its task —
  no job is lost to a restart. Idempotency keys make the redelivery harmless.
- explicit per-domain queues so heavy AI generation can scale independently.
- dead-letter handling: tasks that exhaust retries mark their job item
  DEAD_LETTER in the database rather than disappearing.
"""
from celery import Celery
from celery.signals import setup_logging as celery_setup_logging
from kombu import Queue

from app.core.config import settings
from app.core.logging import configure_logging

celery_app = Celery(
    "catalyst",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "app.workers.tasks.imports",
        "app.workers.tasks.shopify_sync",
        "app.workers.tasks.audits",
        "app.workers.tasks.generation",
        "app.workers.tasks.duplicates",
        "app.workers.tasks.shopify_push",
        "app.workers.tasks.exports",
        "app.workers.tasks.smart_worker",
        "app.workers.tasks.maintenance",
    ],
)

celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_acks_on_failure_or_timeout=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    result_expires=86400 * 3,
    broker_connection_retry_on_startup=True,
    task_soft_time_limit=1800,
    task_time_limit=2100,
    worker_max_memory_per_child=512_000,  # KB — recycle leaky workers
    task_default_queue="default",
    task_queues=[
        Queue("default"),
        Queue("imports"),
        Queue("audits"),
        Queue("generation"),
        Queue("images"),
        Queue("duplicates"),
        Queue("seo"),
        Queue("handles"),
        Queue("shopify_sync"),
        Queue("shopify_updates"),
        Queue("exports"),
        Queue("smart_worker"),
    ],
    task_routes={
        "app.workers.tasks.imports.*": {"queue": "imports"},
        "app.workers.tasks.shopify_sync.*": {"queue": "shopify_sync"},
        "app.workers.tasks.audits.*": {"queue": "audits"},
        "app.workers.tasks.generation.*": {"queue": "generation"},
        "app.workers.tasks.duplicates.*": {"queue": "duplicates"},
        "app.workers.tasks.shopify_push.*": {"queue": "shopify_updates"},
        "app.workers.tasks.exports.*": {"queue": "exports"},
        "app.workers.tasks.smart_worker.*": {"queue": "smart_worker"},
        "app.workers.tasks.maintenance.*": {"queue": "default"},
    },
    beat_schedule={
        "poll-bulk-operations": {
            "task": "app.workers.tasks.shopify_sync.poll_pending_bulk_operations",
            "schedule": 30.0,
        },
        "provider-health-checks": {
            "task": "app.workers.tasks.maintenance.check_ai_provider_health",
            "schedule": 120.0,
        },
        "recover-interrupted-jobs": {
            "task": "app.workers.tasks.maintenance.recover_interrupted_jobs",
            "schedule": 300.0,
        },
        "smart-worker-scheduler": {
            "task": "app.workers.tasks.smart_worker.run_due_rules",
            "schedule": 300.0,
        },
        "scheduled-shopify-syncs": {
            "task": "app.workers.tasks.shopify_sync.run_scheduled_syncs",
            "schedule": 600.0,
        },
        "refresh-dashboard-metrics": {
            "task": "app.workers.tasks.maintenance.refresh_dashboard_metrics",
            "schedule": 120.0,
        },
    },
)


@celery_setup_logging.connect
def _configure_celery_logging(**_kwargs) -> None:
    configure_logging()
