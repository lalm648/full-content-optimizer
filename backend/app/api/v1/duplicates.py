"""Duplicate review & merge workflow (spec §16). Merges are human-approved,
executed locally with rollback snapshots; Shopify archive of merged-away
products goes through the normal push path if the user requests it."""
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.duplicates import DuplicateGroup, MergeSuggestion
from app.models.enums import DuplicateResolution
from app.models.product import Product, ProductVariant
from app.services.activity import log_activity
from app.workers.dispatch import dispatch

router = APIRouter(prefix="/api/duplicates", tags=["duplicates"])


@router.post("/scan", status_code=202, dependencies=[require_permission("duplicates.review")])
async def start_scan(db: DB, user: CurrentUser, store_id: uuid.UUID | None = None):
    await log_activity(db, "duplicate_scan_requested", user_id=user.id,
                       user_email=user.email, entity_type="store", entity_id=store_id)
    await db.commit()
    from app.workers.tasks.duplicates import scan_store_duplicates
    dispatch(scan_store_duplicates, str(store_id) if store_id else None)
    return {"detail": "duplicate scan queued"}


async def _group_payload(db, group: DuplicateGroup) -> dict:
    product_ids = [i.product_id for i in group.items]
    products = (await db.scalars(
        select(Product).where(Product.id.in_(product_ids))
        .options(selectinload(Product.variants), selectinload(Product.images))
    )).all()
    return {
        "id": str(group.id),
        "kind": group.kind,
        "similarity_score": group.similarity_score,
        "evidence": group.evidence,
        "resolution": group.resolution,
        "resolved_at": group.resolved_at.isoformat() if group.resolved_at else None,
        "recommended_master_id": str(group.recommended_master_id)
        if group.recommended_master_id else None,
        "merge_suggestion": None if group.merge_suggestion is None else {
            "id": str(group.merge_suggestion.id),
            "status": group.merge_suggestion.status,
            "master_product_id": str(group.merge_suggestion.master_product_id)
            if group.merge_suggestion.master_product_id else None,
            "plan": group.merge_suggestion.plan,
        },
        "products": [
            {
                "id": str(p.id), "title": p.title, "handle": p.handle,
                "vendor": p.vendor, "product_type": p.product_type,
                "content_score": p.content_score,
                "image": p.images[0].src if p.images else None,
                "description_preview": (p.body_html or "")[:400],
                "variants": [
                    {"sku": v.sku, "barcode": v.barcode,
                     "options": [v.option1, v.option2, v.option3], "price": v.price}
                    for v in p.variants
                ],
                "is_recommended_master": p.id == group.recommended_master_id,
            }
            for p in products
        ],
    }


@router.get("", dependencies=[require_permission("products.read")])
async def list_groups(
    db: DB, page: Page,
    kind: str | None = None,
    resolution: Annotated[str | None, Query()] = None,
    store_id: uuid.UUID | None = None,
):
    clauses = []
    if kind:
        clauses.append(DuplicateGroup.kind == kind)
    clauses.append(DuplicateGroup.resolution == (resolution or DuplicateResolution.UNRESOLVED))
    if store_id:
        clauses.append(DuplicateGroup.store_id == store_id)
    total = (await db.execute(
        select(func.count()).select_from(DuplicateGroup).where(*clauses)
    )).scalar() or 0
    groups = (await db.scalars(
        select(DuplicateGroup).where(*clauses)
        .order_by(DuplicateGroup.similarity_score.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    items = [await _group_payload(db, g) for g in groups]
    return paged_response(items, total, page)


@router.get("/summary", dependencies=[require_permission("products.read")])
async def duplicates_summary(db: DB):
    rows = (await db.execute(
        select(DuplicateGroup.kind, DuplicateGroup.resolution, func.count())
        .group_by(DuplicateGroup.kind, DuplicateGroup.resolution)
    )).all()
    out: dict = {}
    for kind, resolution, count in rows:
        out.setdefault(kind, {})[resolution] = count
    return out


@router.get("/{group_id}", dependencies=[require_permission("products.read")])
async def get_group(group_id: uuid.UUID, db: DB):
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    return await _group_payload(db, group)


class ResolveRequest(BaseModel):
    note: str | None = None


@router.post("/{group_id}/not-duplicate", dependencies=[require_permission("duplicates.review")])
async def mark_not_duplicate(group_id: uuid.UUID, body: ResolveRequest,
                             db: DB, user: CurrentUser):
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    group.resolution = DuplicateResolution.NOT_DUPLICATE
    group.resolved_by = user.id
    group.resolved_at = datetime.now(UTC)
    group.resolution_note = body.note
    await log_activity(db, "duplicate_marked_not_duplicate", user_id=user.id,
                       user_email=user.email, entity_type="duplicate_group",
                       entity_id=group.id)
    await db.commit()
    return {"ok": True}


@router.post("/{group_id}/keep-both", dependencies=[require_permission("duplicates.review")])
async def keep_both(group_id: uuid.UUID, body: ResolveRequest, db: DB, user: CurrentUser):
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    group.resolution = DuplicateResolution.KEPT_BOTH
    group.resolved_by = user.id
    group.resolved_at = datetime.now(UTC)
    group.resolution_note = body.note
    await log_activity(db, "duplicate_kept_both", user_id=user.id,
                       user_email=user.email, entity_type="duplicate_group",
                       entity_id=group.id)
    await db.commit()
    return {"ok": True}


@router.post("/{group_id}/prepare-merge", status_code=202,
             dependencies=[require_permission("duplicates.review")])
async def prepare_merge(group_id: uuid.UUID, db: DB, user: CurrentUser):
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    from app.workers.tasks.duplicates import prepare_merge_suggestion
    dispatch(prepare_merge_suggestion, str(group_id))
    return {"detail": "merge plan is being prepared"}


class MergeApproveRequest(BaseModel):
    master_product_id: uuid.UUID
    merge_variants: bool = True
    merge_content: bool = True
    archive_others: bool = True


@router.post("/{group_id}/apply-merge", dependencies=[require_permission("duplicates.review")])
async def apply_merge(group_id: uuid.UUID, body: MergeApproveRequest,
                      db: DB, user: CurrentUser):
    """Execute an approved merge plan locally. Explicit approval is this call;
    rollback snapshots were captured when the plan was prepared."""
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    suggestion = group.merge_suggestion
    if suggestion is None or not suggestion.plan:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Prepare the merge plan first")
    if group.resolution != DuplicateResolution.UNRESOLVED:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Group already resolved: {group.resolution}")

    member_ids = [i.product_id for i in group.items]
    if body.master_product_id not in member_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Master must be a member of the group")
    master = await db.get(Product, body.master_product_id)
    others = (await db.scalars(
        select(Product).where(Product.id.in_(
            [pid for pid in member_ids if pid != body.master_product_id]))
    )).all()

    if body.merge_content:
        merged = suggestion.plan.get("merged_content") or {}
        for field, spec in merged.items():
            value = (spec or {}).get("value")
            if value in (None, "", []):
                continue
            if field == "tags":
                master.tags = value
            elif field in ("title", "body_html", "seo_title", "seo_description"):
                setattr(master, field, value)

    moved_variants = 0
    if body.merge_variants:
        for other in others:
            variants = (await db.scalars(
                select(ProductVariant).where(ProductVariant.product_id == other.id)
            )).all()
            existing_skus = {v.sku for v in master.variants if v.sku}
            for v in variants:
                if v.sku and v.sku in existing_skus:
                    continue  # never create duplicate SKUs on the master
                v.product_id = master.id
                v.position = len(master.variants) + moved_variants + 1
                moved_variants += 1

    if body.archive_others:
        for other in others:
            other.is_deleted = True
            other.content_status = "archived"

    suggestion.status = "applied"
    suggestion.master_product_id = master.id
    suggestion.approved_by = user.id
    suggestion.approved_at = datetime.now(UTC)
    suggestion.applied_at = datetime.now(UTC)
    group.resolution = (
        DuplicateResolution.MERGED_AS_VARIANTS if body.merge_variants
        else DuplicateResolution.MERGED_CONTENT_ONLY
    )
    group.resolved_by = user.id
    group.resolved_at = datetime.now(UTC)
    await log_activity(db, "merge_applied", user_id=user.id, user_email=user.email,
                       entity_type="duplicate_group", entity_id=group.id,
                       product_id=master.id,
                       detail={"moved_variants": moved_variants,
                               "archived": [str(o.id) for o in others if body.archive_others]})
    await db.commit()
    return {"ok": True, "master_product_id": str(master.id),
            "moved_variants": moved_variants}


@router.post("/{group_id}/rollback-merge", dependencies=[require_permission("duplicates.review")])
async def rollback_merge(group_id: uuid.UUID, db: DB, user: CurrentUser):
    group = await db.get(DuplicateGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    suggestion = group.merge_suggestion
    if suggestion is None or suggestion.status != "applied":
        raise HTTPException(status.HTTP_409_CONFLICT, "No applied merge to roll back")
    snapshots = (suggestion.rollback_data or {}).get("snapshots") or []
    if not snapshots:
        raise HTTPException(status.HTTP_409_CONFLICT, "No rollback data recorded")

    for snap in snapshots:
        product = await db.get(Product, uuid.UUID(snap["id"]))
        if product is None:
            continue
        product.title = snap.get("title")
        product.body_html = snap.get("body_html")
        product.handle = snap.get("handle")
        product.tags = snap.get("tags")
        product.seo_title = snap.get("seo_title")
        product.seo_description = snap.get("seo_description")
        product.is_deleted = False
        # Return variants to their original product
        for v_snap in snap.get("variants") or []:
            variant = await db.get(ProductVariant, uuid.UUID(v_snap["id"]))
            if variant is not None:
                variant.product_id = product.id

    suggestion.status = "rolled_back"
    suggestion.rolled_back_at = datetime.now(UTC)
    group.resolution = DuplicateResolution.UNRESOLVED
    group.resolved_by = None
    group.resolved_at = None
    await log_activity(db, "merge_rolled_back", user_id=user.id,
                       user_email=user.email, entity_type="duplicate_group",
                       entity_id=group.id)
    await db.commit()
    return {"ok": True}
