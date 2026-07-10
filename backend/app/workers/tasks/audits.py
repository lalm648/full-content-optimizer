"""Content audit workers: chunked scoring over arbitrarily large product sets."""
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.logging import get_logger
from app.db.session import worker_session
from app.models.audit import AuditIssue, ContentAudit
from app.models.enums import FieldStatus
from app.models.product import Product
from app.services.audit_engine import (
    ENGINE_VERSION,
    CorpusIndex,
    ProductSnapshot,
    audit_product,
    build_corpus_index,
    strip_html,
)
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

CHUNK = 500


def _snapshot(product: Product) -> ProductSnapshot:
    return ProductSnapshot(
        id=str(product.id),
        title=product.title,
        body_html=product.body_html,
        vendor=product.vendor,
        brand=product.brand,
        product_type=product.product_type,
        category=product.category,
        tags=product.tags or [],
        handle=product.handle,
        seo_title=product.seo_title,
        seo_description=product.seo_description,
        facts=product.facts or {},
        images=[{"src": i.src, "alt_text": i.alt_text} for i in product.images],
        variants=[
            {"sku": v.sku, "barcode": v.barcode, "option1": v.option1,
             "option2": v.option2, "option3": v.option3}
            for v in product.variants
        ],
        metafields_count=0,
    )


def _build_corpus(db, filter_clause) -> CorpusIndex:
    rows = []
    offset = 0
    while True:
        products = db.scalars(
            select(Product).where(*filter_clause).order_by(Product.id)
            .offset(offset).limit(2000)
        ).all()
        if not products:
            break
        offset += len(products)
        for p in products:
            rows.append({
                "title": p.title,
                "description_text": strip_html(p.body_html),
                "seo_title": p.seo_title,
                "seo_description": p.seo_description,
                "handle": p.handle,
                "skus": [v.sku for v in p.variants if v.sku],
                "barcodes": [v.barcode for v in p.variants if v.barcode],
            })
    return build_corpus_index(rows)


def _audit_products(db, filter_clause) -> dict:
    corpus = _build_corpus(db, filter_clause)
    audited = 0
    offset = 0
    while True:
        products = db.scalars(
            select(Product).where(*filter_clause).order_by(Product.id)
            .offset(offset).limit(CHUNK)
        ).all()
        if not products:
            break
        offset += len(products)
        for product in products:
            result = audit_product(_snapshot(product), corpus)
            counts = result.severity_counts()
            audit = ContentAudit(
                product_id=product.id,
                overall_score=result.overall_score,
                seo_score=result.seo_score,
                completeness_score=result.completeness_score,
                uniqueness_score=result.uniqueness_score,
                readability_score=result.readability_score,
                conversion_score=result.conversion_score,
                technical_score=result.technical_score,
                image_score=result.image_score,
                issue_count=len(result.issues),
                critical_count=counts["critical"],
                high_count=counts["high"],
                medium_count=counts["medium"],
                low_count=counts["low"],
                engine_version=ENGINE_VERSION,
            )
            db.add(audit)
            db.flush()
            # Resolve previous open issues; write fresh ones
            db.query(AuditIssue).filter(
                AuditIssue.product_id == product.id,
                AuditIssue.is_resolved.is_(False),
            ).update({"is_resolved": True, "resolved_at": datetime.now(UTC)})
            for issue in result.issues:
                db.add(AuditIssue(
                    audit_id=audit.id,
                    product_id=product.id,
                    code=issue.code,
                    severity=issue.severity,
                    field_name=issue.field_name,
                    message=issue.message,
                    detail=issue.detail,
                ))
            # Denormalize for fast filtering
            product.content_score = result.overall_score
            product.seo_score = result.seo_score
            product.completeness_score = result.completeness_score
            product.uniqueness_score = result.uniqueness_score
            product.readability_score = result.readability_score
            product.conversion_score = result.conversion_score
            product.technical_score = result.technical_score
            product.image_score = result.image_score
            product.last_audited_at = datetime.now(UTC)
            if product.content_status == FieldStatus.IMPORTED:
                product.content_status = (
                    FieldStatus.NEEDS_CONTENT
                    if counts["critical"] or counts["high"]
                    else FieldStatus.SCANNED
                )
            audited += 1
        db.commit()
    return {"audited": audited}


@celery_app.task(name="app.workers.tasks.audits.audit_store")
def audit_store(store_id: str) -> dict:
    with worker_session() as db:
        return _audit_products(
            db, [Product.store_id == uuid.UUID(store_id), Product.is_deleted.is_(False)]
        )


@celery_app.task(name="app.workers.tasks.audits.audit_import_batch")
def audit_import_batch(batch_id: str) -> dict:
    with worker_session() as db:
        return _audit_products(
            db, [Product.import_batch_id == uuid.UUID(batch_id),
                 Product.is_deleted.is_(False)]
        )


@celery_app.task(name="app.workers.tasks.audits.audit_products")
def audit_products(product_ids: list[str]) -> dict:
    with worker_session() as db:
        ids = [uuid.UUID(pid) for pid in product_ids]
        return _audit_products(db, [Product.id.in_(ids)])


@celery_app.task(name="app.workers.tasks.audits.audit_all")
def audit_all() -> dict:
    with worker_session() as db:
        return _audit_products(db, [Product.is_deleted.is_(False)])
