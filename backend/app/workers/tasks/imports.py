"""CSV/XLSX import worker."""
from datetime import UTC, datetime

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.enums import JobStatus
from app.models.imports import ImportBatch, ImportFile
from app.services.activity import log_activity_sync
from app.services.csv_import import run_import
from app.services.csv_sniffer import SniffResult
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(bind=True, max_retries=2, name="app.workers.tasks.imports.process_import_file")
def process_import_file(self, batch_id: str) -> dict:
    with worker_session() as db:
        batch = db.get(ImportBatch, batch_id)
        if batch is None:
            return {"error": "batch not found"}
        import_file = db.get(ImportFile, batch.import_file_id)
        if import_file is None:
            batch.status = JobStatus.FAILED
            batch.errors = [{"error": "import file missing"}]
            return {"error": "import file missing"}

        batch.status = JobStatus.RUNNING
        batch.started_at = datetime.now(UTC)
        batch.celery_task_id = self.request.id
        db.commit()

        sniff = SniffResult(
            encoding=import_file.encoding or "utf-8",
            has_bom=import_file.has_bom,
            delimiter=import_file.delimiter or ",",
            quote_char=import_file.quote_char or '"',
            line_ending=import_file.line_ending or "\n",
            header_row_index=import_file.header_row_index or 0,
            columns=import_file.columns or [],
            is_shopify_format=import_file.is_shopify_format,
            handle_column=import_file.handle_column,
            sku_column=import_file.sku_column,
            is_excel=import_file.mime_type in (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.ms-excel",
            ) or import_file.original_filename.lower().endswith((".xlsx", ".xls")),
        )

        def on_progress(counters) -> None:
            batch.processed_rows = counters.rows
            batch.total_products = counters.products
            batch.total_variants = counters.variants
            batch.total_images = counters.images
            db.commit()

        try:
            counters = run_import(db, import_file, batch, sniff,
                                  store_id=batch.store_id, progress_cb=on_progress)
        except Exception as exc:
            logger.exception("import_failed", batch_id=batch_id)
            batch.status = JobStatus.FAILED
            batch.errors = [{"error": str(exc)[:1000]}]
            db.commit()
            raise self.retry(exc=exc, countdown=30)

        batch.total_rows = counters.rows
        batch.processed_rows = counters.rows
        batch.total_products = counters.products
        batch.total_variants = counters.variants
        batch.total_images = counters.images
        batch.error_count = len(counters.errors)
        batch.errors = counters.errors[:200]
        batch.status = (
            JobStatus.COMPLETED_WITH_ERRORS if counters.errors else JobStatus.COMPLETED
        )
        batch.completed_at = datetime.now(UTC)
        log_activity_sync(
            db, "csv_import_completed",
            entity_type="import_batch", entity_id=batch.id, batch_id=str(batch.id),
            detail={"rows": counters.rows, "products": counters.products,
                    "variants": counters.variants, "errors": len(counters.errors)},
        )
        db.commit()

        # Chain: audit everything that was just imported
        from app.workers.dispatch import dispatch
        from app.workers.tasks.audits import audit_import_batch
        dispatch(audit_import_batch, str(batch.id))

        return {"rows": counters.rows, "products": counters.products,
                "variants": counters.variants, "images": counters.images,
                "errors": len(counters.errors)}
