"""CSV export worker (spec §18)."""
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.enums import ExportStatus
from app.models.imports import ImportFile
from app.models.jobs import ExportJob
from app.services.activity import log_activity_sync
from app.services.csv_export import export_import_file
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(bind=True, max_retries=2, name="app.workers.tasks.exports.run_export_job")
def run_export_job(self, export_job_id: str) -> dict:
    with worker_session() as db:
        job = db.get(ExportJob, export_job_id)
        if job is None:
            return {"error": "job not found"}
        import_file = db.get(ImportFile, job.import_file_id) if job.import_file_id else None
        if import_file is None:
            job.status = ExportStatus.FAILED
            job.error_message = "export requires an import file (row-replay export)"
            return {"error": job.error_message}

        job.status = ExportStatus.RUNNING
        job.started_at = datetime.now(UTC)
        job.celery_task_id = self.request.id
        db.commit()

        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        base = Path(import_file.original_filename).stem
        filename = f"{base}-optimized-{stamp}.csv"
        output_path = Path(settings.storage_dir) / "exports" / str(job.id) / filename

        try:
            job.status = ExportStatus.VALIDATING
            db.commit()
            report = export_import_file(
                db, import_file, output_path,
                field_allowlist=(job.options or {}).get("fields"),
            )
        except Exception as exc:
            logger.exception("export_failed", job_id=export_job_id)
            job.status = ExportStatus.FAILED
            job.error_message = str(exc)[:2000]
            db.commit()
            raise self.retry(exc=exc, countdown=30)

        job.output_path = str(output_path)
        job.output_filename = filename
        job.row_count = report.total_rows
        job.product_count = report.total_products
        job.variant_count = report.total_variants
        job.changed_field_count = report.changed_cells
        job.validation_report = report.as_dict()
        job.is_shopify_ready = report.is_shopify_ready
        # An export with critical validation failures is downloadable for
        # inspection but explicitly NOT labeled Shopify Ready (spec §18, §33).
        if not report.is_shopify_ready:
            job.status = ExportStatus.BLOCKED
        elif report.warnings:
            job.status = ExportStatus.READY_WITH_WARNINGS
        else:
            job.status = ExportStatus.READY
        job.completed_at = datetime.now(UTC)
        log_activity_sync(
            db, "csv_export_completed",
            entity_type="export_job", entity_id=job.id,
            detail={"rows": report.total_rows, "changed_cells": report.changed_cells,
                    "shopify_ready": report.is_shopify_ready},
        )
        db.commit()
        return {"status": job.status, "rows": report.total_rows,
                "shopify_ready": report.is_shopify_ready}
