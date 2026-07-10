"""Product APIs: server-side filtered/paginated table, detail, manual create,
facts/locks editing, version history and rollback."""
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.audit import AuditIssue
from app.models.enums import FieldStatus, ProductSource
from app.models.generation import GeneratedField
from app.models.product import (
    Product,
    ProductContentVersion,
    ProductImage,
    ProductVariant,
)
from app.services.activity import log_activity

router = APIRouter(prefix="/api/products", tags=["products"])

SORTABLE = {
    "title": Product.title,
    "vendor": Product.vendor,
    "product_type": Product.product_type,
    "content_score": Product.content_score,
    "updated_at": Product.updated_at,
    "created_at": Product.created_at,
    "handle": Product.handle,
    "status": Product.status,
}


def build_product_filters(
    search: str | None = None,
    store_id: uuid.UUID | None = None,
    import_file_id: uuid.UUID | None = None,
    import_batch_id: uuid.UUID | None = None,
    source: str | None = None,
    vendor: str | None = None,
    brand: str | None = None,
    product_type: str | None = None,
    category: str | None = None,
    status_filter: str | None = None,
    content_status: str | None = None,
    max_score: float | None = None,
    min_score: float | None = None,
    missing: list[str] | None = None,
    sku: str | None = None,
    issue_code: str | None = None,
):
    clauses = [Product.is_deleted.is_(False)]
    if issue_code:
        clauses.append(Product.id.in_(
            select(AuditIssue.product_id).where(
                AuditIssue.code == issue_code,
                AuditIssue.is_resolved.is_(False))
        ))
    if search:
        term = f"%{search.strip()}%"
        clauses.append(or_(
            Product.title.ilike(term),
            Product.handle.ilike(term),
            Product.vendor.ilike(term),
            Product.id.in_(
                select(ProductVariant.product_id).where(ProductVariant.sku.ilike(term))
            ),
        ))
    if store_id:
        clauses.append(Product.store_id == store_id)
    if import_file_id:
        clauses.append(Product.import_file_id == import_file_id)
    if import_batch_id:
        clauses.append(Product.import_batch_id == import_batch_id)
    if source:
        clauses.append(Product.source == source)
    if vendor:
        clauses.append(Product.vendor == vendor)
    if brand:
        clauses.append(Product.brand == brand)
    if product_type:
        clauses.append(Product.product_type == product_type)
    if category:
        clauses.append(Product.category == category)
    if status_filter:
        clauses.append(Product.status == status_filter)
    if content_status:
        clauses.append(Product.content_status == content_status)
    if max_score is not None:
        clauses.append(Product.content_score < max_score)
    if min_score is not None:
        clauses.append(Product.content_score >= min_score)
    if sku:
        clauses.append(Product.id.in_(
            select(ProductVariant.product_id).where(ProductVariant.sku == sku)
        ))
    for missing_kind in missing or []:
        if missing_kind == "description":
            clauses.append(or_(Product.body_html.is_(None),
                               func.length(Product.body_html) < 20))
        elif missing_kind == "seo_title":
            clauses.append(or_(Product.seo_title.is_(None), Product.seo_title == ""))
        elif missing_kind == "meta_description":
            clauses.append(or_(Product.seo_description.is_(None),
                               Product.seo_description == ""))
        elif missing_kind == "handle":
            clauses.append(or_(Product.handle.is_(None), Product.handle == ""))
        elif missing_kind == "alt_text":
            clauses.append(Product.id.in_(
                select(ProductImage.product_id).where(
                    or_(ProductImage.alt_text.is_(None), ProductImage.alt_text == ""))
            ))
        elif missing_kind == "tags":
            clauses.append(or_(Product.tags.is_(None),
                               cast(Product.tags, String) == "[]"))
        elif missing_kind == "title":
            clauses.append(or_(Product.title.is_(None), Product.title == ""))
    return clauses


def _row(product: Product, draft_counts: dict | None = None) -> dict:
    first_image = product.images[0] if product.images else None
    return {
        "id": str(product.id),
        "title": product.title,
        "handle": product.handle,
        "vendor": product.vendor,
        "brand": product.brand,
        "product_type": product.product_type,
        "category": product.category,
        "status": product.status,
        "source": product.source,
        "sku": product.variants[0].sku if product.variants else None,
        "variant_count": len(product.variants),
        "image": first_image.src if first_image else None,
        "image_count": len(product.images),
        "missing_alt_count": sum(1 for i in product.images if not (i.alt_text or "").strip()),
        "tags": product.tags or [],
        "has_description": bool((product.body_html or "").strip()),
        "has_seo_title": bool((product.seo_title or "").strip()),
        "has_meta_description": bool((product.seo_description or "").strip()),
        "content_score": product.content_score,
        "seo_score": product.seo_score,
        "content_status": product.content_status,
        "sync_status": product.sync_status,
        "draft_count": (draft_counts or {}).get(product.id, 0),
        "shopify_gid": product.shopify_gid,
        "last_audited_at": product.last_audited_at.isoformat() if product.last_audited_at else None,
        "updated_at": product.updated_at.isoformat(),
    }


@router.get("", dependencies=[require_permission("products.read")])
async def list_products(
    db: DB,
    page: Page,
    search: str | None = None,
    store_id: uuid.UUID | None = None,
    import_file_id: uuid.UUID | None = None,
    import_batch_id: uuid.UUID | None = None,
    source: str | None = None,
    vendor: str | None = None,
    brand: str | None = None,
    product_type: str | None = None,
    category: str | None = None,
    product_status: str | None = Query(None, alias="status"),
    content_status: str | None = None,
    max_score: float | None = None,
    min_score: float | None = None,
    missing: Annotated[list[str] | None, Query()] = None,
    sku: str | None = None,
    issue_code: str | None = None,
):
    clauses = build_product_filters(
        search, store_id, import_file_id, import_batch_id, source, vendor, brand,
        product_type, category, product_status, content_status, max_score,
        min_score, missing, sku, issue_code,
    )
    total = (await db.execute(
        select(func.count()).select_from(Product).where(*clauses)
    )).scalar() or 0

    order_col = SORTABLE.get(page.sort_by or "updated_at", Product.updated_at)
    order = order_col.asc() if page.sort_dir == "asc" else order_col.desc()
    products = (await db.scalars(
        select(Product).where(*clauses).order_by(order, Product.id)
        .offset(page.offset).limit(page.page_size)
    )).all()

    ids = [p.id for p in products]
    draft_counts: dict = {}
    if ids:
        rows = await db.execute(
            select(GeneratedField.product_id, func.count()).where(
                GeneratedField.product_id.in_(ids),
                GeneratedField.status.in_([FieldStatus.GENERATED_DRAFT,
                                           FieldStatus.NEEDS_REVIEW]),
            ).group_by(GeneratedField.product_id)
        )
        draft_counts = {pid: n for pid, n in rows}

    return paged_response([_row(p, draft_counts) for p in products], total, page)


@router.get("/facets", dependencies=[require_permission("products.read")])
async def product_facets(db: DB, store_id: uuid.UUID | None = None):
    """Distinct filter values for the table UI."""
    clauses = [Product.is_deleted.is_(False)]
    if store_id:
        clauses.append(Product.store_id == store_id)

    async def distinct(col):
        rows = await db.scalars(
            select(func.distinct(col)).where(*clauses, col.isnot(None)).limit(500)
        )
        return sorted(v for v in rows if v)

    return {
        "vendors": await distinct(Product.vendor),
        "brands": await distinct(Product.brand),
        "product_types": await distinct(Product.product_type),
        "categories": await distinct(Product.category),
        "statuses": await distinct(Product.status),
        "sources": [s.value for s in ProductSource],
        "content_statuses": [s.value for s in FieldStatus],
    }


@router.get("/{product_id}", dependencies=[require_permission("products.read")])
async def get_product(product_id: uuid.UUID, db: DB):
    product = (await db.scalars(
        select(Product).where(Product.id == product_id)
        .options(selectinload(Product.variants), selectinload(Product.images))
    )).first()
    if product is None or product.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")

    issues = (await db.scalars(
        select(AuditIssue).where(
            AuditIssue.product_id == product_id, AuditIssue.is_resolved.is_(False)
        ).order_by(AuditIssue.severity)
    )).all()
    drafts = (await db.scalars(
        select(GeneratedField).where(GeneratedField.product_id == product_id)
        .order_by(GeneratedField.created_at.desc()).limit(100)
    )).all()

    return {
        **_row(product),
        "body_html": product.body_html,
        "seo_title": product.seo_title,
        "seo_description": product.seo_description,
        "facts": product.facts or {},
        "keywords": product.keywords or [],
        "locked_fields": product.locked_fields or [],
        "options": product.options or [],
        "collections": product.collections or [],
        "scores": {
            "overall": product.content_score,
            "seo": product.seo_score,
            "completeness": product.completeness_score,
            "uniqueness": product.uniqueness_score,
            "readability": product.readability_score,
            "conversion": product.conversion_score,
            "technical": product.technical_score,
            "image": product.image_score,
        },
        "variants": [
            {"id": str(v.id), "sku": v.sku, "barcode": v.barcode, "price": v.price,
             "compare_at_price": v.compare_at_price, "position": v.position,
             "option1": v.option1, "option2": v.option2, "option3": v.option3,
             "inventory_quantity": v.inventory_quantity}
            for v in product.variants
        ],
        "images": [
            {"id": str(i.id), "src": i.src, "position": i.position,
             "alt_text": i.alt_text, "analysis": i.analysis,
             "analysis_status": i.analysis_status}
            for i in product.images
        ],
        "issues": [
            {"id": str(i.id), "code": i.code, "severity": i.severity,
             "field": i.field_name, "message": i.message}
            for i in issues
        ],
        "drafts": [
            {"id": str(d.id), "field_name": d.field_name, "status": d.status,
             "generated_value": d.generated_value, "edited_value": d.edited_value,
             "original_value": d.original_value, "confidence": d.confidence,
             "model_name": d.model_name, "version_label": d.version_label,
             "created_at": d.created_at.isoformat()}
            for d in drafts
        ],
    }


class ManualProductCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    brand: str | None = None
    vendor: str | None = None
    sku: str | None = None
    product_type: str | None = None
    category: str | None = None
    description_html: str | None = None
    keywords: list[str] = []
    facts: dict = {}
    store_id: uuid.UUID | None = None
    image_urls: list[str] = []


@router.post("", status_code=201, dependencies=[require_permission("products.write")])
async def create_product(body: ManualProductCreate, db: DB, user: CurrentUser):
    product = Product(
        source=ProductSource.MANUAL,
        store_id=body.store_id,
        title=body.title,
        brand=body.brand,
        vendor=body.vendor or body.brand,
        product_type=body.product_type,
        category=body.category,
        body_html=body.description_html,
        keywords=body.keywords,
        facts=body.facts,
        content_status=FieldStatus.IMPORTED,
    )
    db.add(product)
    await db.flush()
    if body.sku:
        db.add(ProductVariant(product_id=product.id, position=1, sku=body.sku))
    for i, url in enumerate(body.image_urls[:20]):
        db.add(ProductImage(product_id=product.id, src=url, position=i + 1))
    await log_activity(db, "product_created", user_id=user.id, user_email=user.email,
                       entity_type="product", entity_id=product.id,
                       product_id=product.id, new_value=body.title)
    await db.commit()
    from app.workers.dispatch import dispatch
    from app.workers.tasks.audits import audit_products
    dispatch(audit_products, [str(product.id)])
    return {"id": str(product.id)}


class ProductMetaUpdate(BaseModel):
    facts: dict | None = None
    keywords: list[str] | None = None
    locked_fields: list[str] | None = None


@router.patch("/{product_id}/meta", dependencies=[require_permission("products.write")])
async def update_product_meta(product_id: uuid.UUID, body: ProductMetaUpdate,
                              db: DB, user: CurrentUser):
    product = await db.get(Product, product_id)
    if product is None or product.is_deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    if body.facts is not None:
        product.facts = body.facts
    if body.keywords is not None:
        product.keywords = body.keywords
    if body.locked_fields is not None:
        product.locked_fields = body.locked_fields
    await log_activity(db, "product_meta_updated", user_id=user.id,
                       user_email=user.email, entity_type="product",
                       entity_id=product.id, product_id=product.id,
                       detail=body.model_dump(exclude_none=True))
    await db.commit()
    return {"ok": True}


@router.get("/{product_id}/history", dependencies=[require_permission("products.read")])
async def product_history(product_id: uuid.UUID, db: DB):
    versions = (await db.scalars(
        select(ProductContentVersion)
        .where(ProductContentVersion.product_id == product_id)
        .order_by(ProductContentVersion.field_name,
                  ProductContentVersion.version.desc())
        .limit(500)
    )).all()
    return [
        {"id": str(v.id), "field_name": v.field_name, "version": v.version,
         "value": v.value, "source": v.source,
         "created_at": v.created_at.isoformat()}
        for v in versions
    ]


class RollbackRequest(BaseModel):
    version_id: uuid.UUID


@router.post("/{product_id}/rollback", dependencies=[require_permission("products.write")])
async def rollback_field(product_id: uuid.UUID, body: RollbackRequest,
                         db: DB, user: CurrentUser):
    """Restore a historical field value locally (a new version is appended —
    history is never rewritten). Pushing the restored value to Shopify goes
    through the normal approval flow."""
    product = await db.get(Product, product_id)
    version = await db.get(ProductContentVersion, body.version_id)
    if product is None or version is None or version.product_id != product_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")

    attr_map = {"title": "title", "description": "body_html",
                "seo_title": "seo_title", "meta_description": "seo_description",
                "handle": "handle", "product_type": "product_type",
                "category": "category"}
    attr = attr_map.get(version.field_name)
    if attr is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Field '{version.field_name}' cannot be rolled back")
    old_value = getattr(product, attr)
    setattr(product, attr, version.value)

    latest = (await db.scalars(
        select(ProductContentVersion)
        .where(ProductContentVersion.product_id == product_id,
               ProductContentVersion.field_name == version.field_name)
        .order_by(ProductContentVersion.version.desc())
    )).first()
    db.add(ProductContentVersion(
        product_id=product_id, field_name=version.field_name,
        value=version.value, version=(latest.version + 1) if latest else 1,
        source="rollback", created_by=user.id,
    ))
    await log_activity(db, "field_rolled_back", user_id=user.id,
                       user_email=user.email, entity_type="product",
                       entity_id=product_id, product_id=product_id,
                       field_name=version.field_name,
                       original_value=old_value, new_value=version.value)
    await db.commit()
    return {"ok": True}
