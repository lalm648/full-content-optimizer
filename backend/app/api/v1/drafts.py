"""Draft review & approvals (spec §15, §20): comparison payloads, per-field
approve/reject/edit/regenerate, bulk actions. Approval writes the value to the
local product + version history; Shopify push is a separate explicit step."""
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import FieldStatus
from app.models.generation import ApprovalRecord, GeneratedField
from app.models.product import Product, ProductContentVersion
from app.services.activity import log_activity
from app.services.audit_engine import strip_html

router = APIRouter(prefix="/api/drafts", tags=["drafts"])

REVIEWABLE = [FieldStatus.GENERATED_DRAFT, FieldStatus.NEEDS_REVIEW]
ATTR_MAP = {
    "title": "title", "description": "body_html", "seo_title": "seo_title",
    "meta_description": "seo_description", "handle": "handle",
    "product_type": "product_type", "category": "category",
}


def _compare_row(gf: GeneratedField, product_title: str | None = None) -> dict:
    generated = gf.edited_value if gf.edited_value is not None else gf.generated_value
    original_text = strip_html(gf.original_value) if gf.field_name == "description" else (gf.original_value or "")
    generated_text = strip_html(generated) if gf.field_name == "description" else (generated or "")
    return {
        "id": str(gf.id),
        "product_id": str(gf.product_id),
        "product_title": product_title,
        "field_name": gf.field_name,
        "status": gf.status,
        "version_label": gf.version_label,
        "original_value": gf.original_value,
        "generated_value": gf.generated_value,
        "edited_value": gf.edited_value,
        "original_chars": len(original_text),
        "original_words": len(original_text.split()) if original_text else 0,
        "generated_chars": len(generated_text),
        "generated_words": len(generated_text.split()) if generated_text else 0,
        "confidence": gf.confidence,
        "validation": gf.validation,
        "model_name": gf.model_name,
        "prompt_version": gf.prompt_version,
        "rejection_reason": gf.rejection_reason,
        "created_at": gf.created_at.isoformat(),
        "approved_at": gf.approved_at.isoformat() if gf.approved_at else None,
    }


@router.get("", dependencies=[require_permission("drafts.review", "products.read")])
async def list_drafts(
    db: DB, page: Page,
    field_name: str | None = None,
    draft_status: Annotated[str | None, Query(alias="status")] = None,
    product_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    search: str | None = None,
):
    clauses = []
    if field_name:
        clauses.append(GeneratedField.field_name == field_name)
    if draft_status:
        clauses.append(GeneratedField.status == draft_status)
    else:
        clauses.append(GeneratedField.status.in_(REVIEWABLE))
    if product_id:
        clauses.append(GeneratedField.product_id == product_id)
    if job_id:
        clauses.append(GeneratedField.job_id == job_id)
    if search:
        clauses.append(GeneratedField.product_id.in_(
            select(Product.id).where(Product.title.ilike(f"%{search}%"))
        ))

    total = (await db.execute(
        select(func.count()).select_from(GeneratedField).where(*clauses)
    )).scalar() or 0
    rows = (await db.execute(
        select(GeneratedField, Product.title)
        .join(Product, Product.id == GeneratedField.product_id)
        .where(*clauses)
        .order_by(GeneratedField.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_compare_row(gf, title) for gf, title in rows], total, page)


@router.get("/summary", dependencies=[require_permission("products.read")])
async def drafts_summary(db: DB):
    rows = (await db.execute(
        select(GeneratedField.status, GeneratedField.field_name, func.count())
        .group_by(GeneratedField.status, GeneratedField.field_name)
    )).all()
    summary: dict = {}
    for status_val, field_name, count in rows:
        summary.setdefault(status_val, {})[field_name] = count
    return summary


async def _record(db, gf: GeneratedField, user, action: str,
                  prev: str | None, new: str | None, note: str | None = None) -> None:
    db.add(ApprovalRecord(
        generated_field_id=gf.id, product_id=gf.product_id, user_id=user.id,
        action=action, field_name=gf.field_name,
        previous_value=prev, new_value=new, note=note,
    ))
    await log_activity(db, f"draft_{action}", user_id=user.id, user_email=user.email,
                       entity_type="generated_field", entity_id=gf.id,
                       product_id=gf.product_id, field_name=gf.field_name,
                       original_value=prev, new_value=new,
                       approval_state=gf.status)


async def _apply_approval(db, gf: GeneratedField, user) -> None:
    """Write the approved value onto the product + append a content version."""
    product = await db.get(Product, gf.product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product no longer exists")
    value = gf.edited_value if gf.edited_value is not None else gf.generated_value
    if value is None or value == "":
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Cannot approve an empty value")

    attr = ATTR_MAP.get(gf.field_name)
    if attr:
        setattr(product, attr, value)
    elif gf.field_name == "tags":
        try:
            product.tags = json.loads(value)
        except json.JSONDecodeError:
            product.tags = [t.strip() for t in value.split(",") if t.strip()]
    elif gf.field_name == "image_alt_text":
        target = None
        if gf.image_id:
            target = next((i for i in product.images if i.id == gf.image_id), None)
        if target is None and product.images:
            target = product.images[0]
        if target:
            target.alt_text = value
    # bullet_points / usp / metafields / search_synonyms stay as approved drafts
    # consumed by exports & Shopify metafield push — no direct product column.

    latest = (await db.scalars(
        select(ProductContentVersion)
        .where(ProductContentVersion.product_id == product.id,
               ProductContentVersion.field_name == gf.field_name)
        .order_by(ProductContentVersion.version.desc())
    )).first()
    db.add(ProductContentVersion(
        product_id=product.id, field_name=gf.field_name, value=value,
        version=(latest.version + 1) if latest else 1,
        source="generation", generated_field_id=gf.id, created_by=user.id,
    ))


class ApproveRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


@router.post("/approve", dependencies=[require_permission("drafts.review")])
async def approve_drafts(body: ApproveRequest, db: DB, user: CurrentUser):
    fields = (await db.scalars(
        select(GeneratedField).where(GeneratedField.id.in_(body.ids))
    )).all()
    approved, skipped = [], []
    for gf in fields:
        if gf.status not in (*REVIEWABLE, FieldStatus.REJECTED):
            skipped.append({"id": str(gf.id), "reason": f"status is {gf.status}"})
            continue
        value = gf.edited_value if gf.edited_value is not None else gf.generated_value
        if not value:
            skipped.append({"id": str(gf.id), "reason": "empty value"})
            continue
        await _apply_approval(db, gf, user)
        gf.status = FieldStatus.APPROVED
        gf.approved_by = user.id
        gf.approved_at = datetime.now(UTC)
        gf.rejected_by = None
        gf.rejected_at = None
        gf.rejection_reason = None
        await _record(db, gf, user, "approved", gf.original_value, value)
        approved.append(str(gf.id))
    await db.commit()
    return {"approved": approved, "skipped": skipped}


class RejectRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/reject", dependencies=[require_permission("drafts.review")])
async def reject_drafts(body: RejectRequest, db: DB, user: CurrentUser):
    fields = (await db.scalars(
        select(GeneratedField).where(GeneratedField.id.in_(body.ids))
    )).all()
    rejected = []
    for gf in fields:
        if gf.status not in REVIEWABLE:
            continue
        gf.status = FieldStatus.REJECTED
        gf.rejected_by = user.id
        gf.rejected_at = datetime.now(UTC)
        gf.rejection_reason = body.reason
        await _record(db, gf, user, "rejected", gf.generated_value, None, body.reason)
        rejected.append(str(gf.id))
    await db.commit()
    return {"rejected": rejected}


class EditRequest(BaseModel):
    value: str = Field(min_length=1)


@router.post("/{draft_id}/edit", dependencies=[require_permission("drafts.review")])
async def edit_draft(draft_id: uuid.UUID, body: EditRequest, db: DB, user: CurrentUser):
    gf = await db.get(GeneratedField, draft_id)
    if gf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    if gf.status not in (*REVIEWABLE, FieldStatus.REJECTED):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Draft is {gf.status}; only unapproved drafts are editable")
    prev = gf.edited_value or gf.generated_value
    gf.edited_value = body.value
    gf.status = FieldStatus.NEEDS_REVIEW
    await _record(db, gf, user, "edited", prev, body.value)
    await db.commit()
    return _compare_row(gf)


@router.post("/{draft_id}/restore-original", dependencies=[require_permission("drafts.review")])
async def restore_original(draft_id: uuid.UUID, db: DB, user: CurrentUser):
    """Reject the draft and keep the original value untouched."""
    gf = await db.get(GeneratedField, draft_id)
    if gf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    gf.status = FieldStatus.REJECTED
    gf.rejected_by = user.id
    gf.rejected_at = datetime.now(UTC)
    gf.rejection_reason = "original restored by reviewer"
    await _record(db, gf, user, "restored", gf.generated_value, gf.original_value)
    await db.commit()
    return _compare_row(gf)


class RegenerateRequest(BaseModel):
    instructions: str | None = Field(default=None, max_length=2000)


@router.post("/{draft_id}/regenerate", status_code=202,
             dependencies=[require_permission("drafts.review")])
async def regenerate_draft(draft_id: uuid.UUID, body: RegenerateRequest,
                           db: DB, user: CurrentUser):
    gf = await db.get(GeneratedField, draft_id)
    if gf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    gf.status = FieldStatus.REGENERATION_REQUESTED
    gf.regenerate_instructions = body.instructions
    await _record(db, gf, user, "regeneration_requested",
                  gf.generated_value, None, body.instructions)
    await db.commit()

    # Queue a single-product job scoped to this field with the extra instructions
    from app.api.v1.generation import (
        GenerationOptions, JobCreateRequest, ProductSelection, create_job,
    )
    request = JobCreateRequest(
        selection=ProductSelection(product_ids=[gf.product_id]),
        fields=[gf.field_name],
        options=GenerationOptions(
            instructions=body.instructions,
            skip_products_with_pending_drafts=False,
        ),
    )
    result = await create_job(request, db, user)
    return {"detail": "regeneration queued", "job_id": result["job_id"]}


@router.get("/approved", dependencies=[require_permission("products.read")])
async def list_approved(db: DB, page: Page, field_name: str | None = None,
                        store_id: uuid.UUID | None = None):
    clauses = [GeneratedField.status.in_([
        FieldStatus.APPROVED, FieldStatus.READY_FOR_SHOPIFY,
        FieldStatus.SHOPIFY_UPDATE_QUEUED, FieldStatus.UPDATED_IN_SHOPIFY,
        FieldStatus.SHOPIFY_UPDATE_FAILED,
    ])]
    if field_name:
        clauses.append(GeneratedField.field_name == field_name)
    if store_id:
        clauses.append(GeneratedField.product_id.in_(
            select(Product.id).where(Product.store_id == store_id)))
    total = (await db.execute(
        select(func.count()).select_from(GeneratedField).where(*clauses)
    )).scalar() or 0
    rows = (await db.execute(
        select(GeneratedField, Product.title)
        .join(Product, Product.id == GeneratedField.product_id)
        .where(*clauses)
        .order_by(GeneratedField.approved_at.desc().nullslast())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_compare_row(gf, title) for gf, title in rows], total, page)
