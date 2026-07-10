"""Content audit APIs: trigger scans, browse issues, per-product results."""
import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.audit import AuditIssue, ContentAudit
from app.models.product import Product
from app.services.activity import log_activity

router = APIRouter(prefix="/api/audits", tags=["audits"])


class AuditScanRequest(BaseModel):
    store_id: uuid.UUID | None = None
    import_batch_id: uuid.UUID | None = None
    product_ids: list[uuid.UUID] | None = None


@router.post("/scan", status_code=202, dependencies=[require_permission("generation.run", "products.write")])
async def start_scan(body: AuditScanRequest, db: DB, user: CurrentUser):
    from app.workers.tasks.audits import (
        audit_all, audit_import_batch, audit_products, audit_store,
    )
    from app.workers.dispatch import dispatch
    if body.product_ids:
        mode = dispatch(audit_products, [str(p) for p in body.product_ids])
        scope = f"{len(body.product_ids)} products"
    elif body.store_id:
        mode = dispatch(audit_store, str(body.store_id))
        scope = f"store {body.store_id}"
    elif body.import_batch_id:
        mode = dispatch(audit_import_batch, str(body.import_batch_id))
        scope = f"batch {body.import_batch_id}"
    else:
        mode = dispatch(audit_all)
        scope = "all products"
    await log_activity(db, "audit_scan_started", user_id=user.id,
                       user_email=user.email, detail={"scope": scope})
    await db.commit()
    return {"detail": f"audit queued for {scope}", "execution": mode}


@router.get("/issues", dependencies=[require_permission("products.read")])
async def list_issues(
    db: DB, page: Page,
    severity: str | None = None,
    code: str | None = None,
    field_name: str | None = None,
    store_id: uuid.UUID | None = None,
    resolved: Annotated[bool, Query()] = False,
):
    clauses = [AuditIssue.is_resolved.is_(resolved)]
    if severity:
        clauses.append(AuditIssue.severity == severity)
    if code:
        clauses.append(AuditIssue.code == code)
    if field_name:
        clauses.append(AuditIssue.field_name == field_name)
    if store_id:
        clauses.append(AuditIssue.product_id.in_(
            select(Product.id).where(Product.store_id == store_id)))

    total = (await db.execute(
        select(func.count()).select_from(AuditIssue).where(*clauses))).scalar() or 0
    rows = (await db.execute(
        select(AuditIssue, Product.title, Product.handle)
        .join(Product, Product.id == AuditIssue.product_id)
        .where(*clauses)
        .order_by(AuditIssue.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([
        {"id": str(i.id), "product_id": str(i.product_id),
         "product_title": title, "product_handle": handle,
         "code": i.code, "severity": i.severity, "field": i.field_name,
         "message": i.message, "detail": i.detail,
         "created_at": i.created_at.isoformat()}
        for i, title, handle in rows
    ], total, page)


@router.get("/summary", dependencies=[require_permission("products.read")])
async def audit_summary(db: DB, store_id: uuid.UUID | None = None):
    clauses = [AuditIssue.is_resolved.is_(False)]
    if store_id:
        clauses.append(AuditIssue.product_id.in_(
            select(Product.id).where(Product.store_id == store_id)))
    by_severity = dict((await db.execute(
        select(AuditIssue.severity, func.count()).where(*clauses)
        .group_by(AuditIssue.severity))).all())
    by_code = (await db.execute(
        select(AuditIssue.code, AuditIssue.severity, func.count()).where(*clauses)
        .group_by(AuditIssue.code, AuditIssue.severity)
        .order_by(func.count().desc()).limit(40))).all()
    product_clauses = [Product.is_deleted.is_(False)]
    if store_id:
        product_clauses.append(Product.store_id == store_id)
    audited = (await db.execute(
        select(func.count()).select_from(Product).where(
            *product_clauses, Product.last_audited_at.isnot(None)))).scalar() or 0
    total_products = (await db.execute(
        select(func.count()).select_from(Product).where(*product_clauses))).scalar() or 0
    avg = (await db.execute(
        select(func.avg(Product.content_score)).where(
            *product_clauses, Product.content_score.isnot(None)))).scalar()
    return {
        "issues_by_severity": by_severity,
        "top_issues": [
            {"code": code, "severity": severity, "count": count}
            for code, severity, count in by_code
        ],
        "products_audited": audited,
        "total_products": total_products,
        "average_score": round(float(avg), 1) if avg else None,
    }


@router.get("/products/{product_id}", dependencies=[require_permission("products.read")])
async def product_audit_history(product_id: uuid.UUID, db: DB):
    audits = (await db.scalars(
        select(ContentAudit).where(ContentAudit.product_id == product_id)
        .order_by(ContentAudit.created_at.desc()).limit(20)
    )).all()
    return [
        {"id": str(a.id), "overall_score": a.overall_score,
         "seo_score": a.seo_score, "completeness_score": a.completeness_score,
         "uniqueness_score": a.uniqueness_score,
         "readability_score": a.readability_score,
         "conversion_score": a.conversion_score,
         "technical_score": a.technical_score, "image_score": a.image_score,
         "issue_count": a.issue_count, "critical": a.critical_count,
         "high": a.high_count, "medium": a.medium_count, "low": a.low_count,
         "created_at": a.created_at.isoformat()}
        for a in audits
    ]
