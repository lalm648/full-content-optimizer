"""URL & handle optimizer (spec §17): analysis, proposals with collision
checks, approval flow (proposals become GeneratedField drafts of 'handle')."""
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import FieldStatus
from app.models.generation import GeneratedField
from app.models.jobs import HandleChange
from app.models.product import Product
from app.services.activity import log_activity
from app.services.handles import analyze_handle, dedupe_handle, generate_handle

router = APIRouter(prefix="/api/handles", tags=["handles"])


@router.get("/issues", dependencies=[require_permission("products.read")])
async def list_handle_issues(db: DB, page: Page, store_id: uuid.UUID | None = None):
    """Products whose handles are missing/weak/duplicated, with analysis."""
    clauses = [Product.is_deleted.is_(False)]
    if store_id:
        clauses.append(Product.store_id == store_id)

    # duplicate handles found in SQL
    dup_handles = set((await db.scalars(
        select(Product.handle).where(*clauses, Product.handle.isnot(None))
        .group_by(Product.handle).having(func.count() > 1)
    )).all())

    candidates = (await db.scalars(
        select(Product).where(
            *clauses,
            or_(
                Product.handle.is_(None),
                Product.handle == "",
                func.length(Product.handle) > 70,
                Product.handle.in_(dup_handles) if dup_handles else Product.id.is_(None),
                Product.handle.op("~")(r"^[0-9-]+$"),
            ),
        ).order_by(Product.updated_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()

    total = (await db.execute(
        select(func.count()).select_from(Product).where(
            *clauses,
            or_(
                Product.handle.is_(None),
                Product.handle == "",
                func.length(Product.handle) > 70,
                Product.handle.in_(dup_handles) if dup_handles else Product.id.is_(None),
                Product.handle.op("~")(r"^[0-9-]+$"),
            ),
        )
    )).scalar() or 0

    items = []
    for p in candidates:
        sku = p.variants[0].sku if p.variants else None
        issues = analyze_handle(p.handle, p.title, sku)
        if p.handle in dup_handles:
            issues.append("duplicate_handle")
        items.append({
            "product_id": str(p.id),
            "title": p.title,
            "current_handle": p.handle,
            "issues": issues,
            "current_url": f"/products/{p.handle}" if p.handle else None,
        })
    return paged_response(items, total, page)


class ProposeRequest(BaseModel):
    product_ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)
    create_redirects: bool = True


@router.post("/propose", dependencies=[require_permission("seo.write", "generation.run")])
async def propose_handles(body: ProposeRequest, db: DB, user: CurrentUser):
    """Deterministic (non-AI) handle proposals with collision-safe suffixes.
    Proposals are stored as 'handle' drafts requiring normal approval."""
    products = (await db.scalars(
        select(Product).where(Product.id.in_(body.product_ids),
                              Product.is_deleted.is_(False))
    )).all()
    if not products:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No products found")

    taken = set((await db.scalars(
        select(Product.handle).where(Product.handle.isnot(None))
    )).all())

    proposals = []
    for p in products:
        if "handle" in (p.locked_fields or []):
            continue
        new_handle = generate_handle(
            p.title or "", p.brand or p.vendor, p.product_type, p.facts or {}
        )
        if p.handle:
            taken.discard(p.handle)
        new_handle = dedupe_handle(new_handle, taken)
        taken.add(new_handle)
        if p.handle:
            taken.add(p.handle)
        if new_handle == p.handle:
            continue

        key = f"handle:{p.id}:{new_handle}"
        existing = (await db.scalars(
            select(GeneratedField).where(GeneratedField.idempotency_key == key)
        )).first()
        if existing:
            gf = existing
        else:
            gf = GeneratedField(
                product_id=p.id,
                field_name="handle",
                original_value=p.handle,
                generated_value=new_handle,
                status=FieldStatus.NEEDS_REVIEW,
                idempotency_key=key,
                model_name="rule-based-optimizer",
                confidence=0.9,
                validation={"warnings": [], "source": "handle_optimizer"},
            )
            db.add(gf)
            await db.flush()
            db.add(HandleChange(
                product_id=p.id, generated_field_id=gf.id,
                old_handle=p.handle, new_handle=new_handle,
                collision_checked=True, redirect_requested=body.create_redirects,
            ))
        proposals.append({
            "product_id": str(p.id),
            "draft_id": str(gf.id),
            "title": p.title,
            "old_handle": p.handle,
            "old_url": f"/products/{p.handle}" if p.handle else None,
            "new_handle": new_handle,
            "new_url": f"/products/{new_handle}",
            "seo_note": "A redirect will be created from the old URL after push."
            if (p.handle and body.create_redirects) else
            ("No redirect requested — old URL will 404 after push."
             if p.handle else "New handle (product had none)."),
        })
    await log_activity(db, "handle_proposals_created", user_id=user.id,
                       user_email=user.email, detail={"count": len(proposals)})
    await db.commit()
    return {"proposals": proposals}


@router.get("/changes", dependencies=[require_permission("products.read")])
async def list_handle_changes(db: DB, page: Page):
    total = (await db.execute(
        select(func.count()).select_from(HandleChange))).scalar() or 0
    changes = (await db.scalars(
        select(HandleChange).order_by(HandleChange.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([
        {"id": str(c.id), "product_id": str(c.product_id),
         "old_handle": c.old_handle, "new_handle": c.new_handle,
         "status": c.status, "redirect_created": c.redirect_created,
         "pushed_at": c.pushed_at.isoformat() if c.pushed_at else None,
         "created_at": c.created_at.isoformat()}
        for c in changes
    ], total, page)
