"""Duplicate detection and merge-plan generation (spec §16).

Scales to 100k+ products by combining:
- exact-match passes done fully in SQL (title, handle, SKU, barcode, description hash)
- fuzzy title matching with blocking (candidates share a vendor + first title token),
  scored with RapidFuzz, so the O(n²) comparison only happens inside small blocks.

Nothing is ever merged automatically: this module only writes DuplicateGroup /
MergeSuggestion rows for human review.
"""
from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.duplicates import DuplicateGroup, DuplicateGroupItem, MergeSuggestion
from app.models.enums import DuplicateKind, DuplicateResolution
from app.models.product import Product, ProductVariant
from app.services.audit_engine import strip_html

FUZZY_TITLE_THRESHOLD = 90.0
POSSIBLE_THRESHOLD = 82.0
BLOCK_LIMIT = 400  # safety valve for degenerate blocks ("Shirt", "Gift Card", …)


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def _desc_hash(body_html: str | None) -> str | None:
    text = _norm(strip_html(body_html))[:2000]
    return hashlib.sha1(text.encode()).hexdigest() if len(text) >= 40 else None


def scan_duplicates(db: Session, store_id: uuid.UUID | None) -> dict:
    """Full duplicate scan. Existing unresolved groups for the store are
    replaced; resolved groups (human decisions) are preserved and their product
    pairs are not re-flagged."""
    resolved_pairs = _load_resolved_pairs(db, store_id)

    q = select(
        Product.id, Product.title, Product.handle, Product.vendor,
        Product.product_type, Product.body_html, Product.brand,
    ).where(Product.is_deleted.is_(False))
    if store_id:
        q = q.where(Product.store_id == store_id)

    rows = db.execute(q).all()
    stats = {"scanned": len(rows), "groups_created": 0}

    # Wipe unresolved machine-generated groups before re-scan (idempotent)
    stale_q = select(DuplicateGroup.id).where(
        DuplicateGroup.resolution == DuplicateResolution.UNRESOLVED
    )
    if store_id:
        stale_q = stale_q.where(DuplicateGroup.store_id == store_id)
    stale = db.scalars(stale_q).all()
    if stale:
        db.query(DuplicateGroup).filter(DuplicateGroup.id.in_(stale)).delete(
            synchronize_session=False
        )
        db.flush()

    by_title: dict[str, list] = defaultdict(list)
    by_handle: dict[str, list] = defaultdict(list)
    by_desc: dict[str, list] = defaultdict(list)
    blocks: dict[tuple, list] = defaultdict(list)

    for r in rows:
        nt = _norm(r.title)
        if nt:
            by_title[nt].append(r)
        if r.handle:
            by_handle[r.handle].append(r)
        dh = _desc_hash(r.body_html)
        if dh:
            by_desc[dh].append(r)
        first_token = nt.split(" ")[0] if nt else ""
        if first_token:
            blocks[(_norm(r.vendor), first_token)].append(r)

    def emit(kind: str, members: list, score: float, evidence: dict) -> None:
        ids = sorted(str(m.id) for m in members)
        if any((a, b) in resolved_pairs for i, a in enumerate(ids) for b in ids[i + 1:]):
            return
        group = DuplicateGroup(
            store_id=store_id,
            kind=kind,
            similarity_score=score,
            evidence=evidence,
            recommended_master_id=_pick_master(members),
        )
        db.add(group)
        db.flush()
        for m in members:
            db.add(DuplicateGroupItem(
                group_id=group.id, product_id=m.id,
                is_master=(m.id == group.recommended_master_id),
            ))
        stats["groups_created"] += 1

    emitted_exact: set[frozenset] = set()

    for nt, members in by_title.items():
        if len(members) > 1:
            key = frozenset(m.id for m in members)
            emitted_exact.add(key)
            emit(DuplicateKind.EXACT_DUPLICATE, members, 100.0,
                 {"matching_fields": ["title"], "title": members[0].title})

    for handle, members in by_handle.items():
        if len(members) > 1:
            emit(DuplicateKind.DUPLICATE_HANDLE, members, 100.0,
                 {"matching_fields": ["handle"], "handle": handle})

    for dh, members in by_desc.items():
        if len(members) > 1 and frozenset(m.id for m in members) not in emitted_exact:
            emit(DuplicateKind.DUPLICATE_CONTENT_ONLY, members, 100.0,
                 {"matching_fields": ["description"], "description_hash": dh})

    # SKU / barcode shared across different products (variant-split signal)
    for column, kind in ((ProductVariant.sku, DuplicateKind.DUPLICATE_SKU),
                         (ProductVariant.barcode, DuplicateKind.DUPLICATE_BARCODE)):
        dup_vals_q = (
            select(column)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(column.isnot(None), Product.is_deleted.is_(False))
        )
        if store_id:
            dup_vals_q = dup_vals_q.where(Product.store_id == store_id)
        dup_vals = db.scalars(
            dup_vals_q.group_by(column)
            .having(func.count(func.distinct(ProductVariant.product_id)) > 1)
        ).all()
        row_lookup = {r.id: r for r in rows}
        for value in dup_vals:
            pids = db.scalars(
                select(func.distinct(ProductVariant.product_id)).where(column == value)
            ).all()
            members = [row_lookup[pid] for pid in pids if pid in row_lookup]
            if len(members) > 1:
                evidence = {"matching_fields": [column.key], "value": value}
                # Same vendor + same normalized type ⇒ likely one product split apart
                if len({_norm(m.vendor) for m in members}) == 1 and len(
                    {_norm(m.product_type) for m in members}
                ) == 1:
                    emit(DuplicateKind.VARIANT_SPLIT, members, 95.0, evidence)
                else:
                    emit(kind, members, 90.0, evidence)

    # Fuzzy title pass inside blocks
    for _, members in blocks.items():
        if len(members) < 2 or len(members) > BLOCK_LIMIT:
            continue
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                na, nb = _norm(a.title), _norm(b.title)
                if na == nb:
                    continue  # exact pass already caught it
                score = fuzz.token_sort_ratio(na, nb)
                if score >= FUZZY_TITLE_THRESHOLD:
                    emit(DuplicateKind.POSSIBLE_DUPLICATE, [a, b], float(score),
                         {"matching_fields": ["title~fuzzy"],
                          "titles": [a.title, b.title],
                          "difference_fields": _diff_fields(a, b)})
                elif score >= POSSIBLE_THRESHOLD and _norm(a.product_type) == _norm(b.product_type):
                    emit(DuplicateKind.SIMILAR_NOT_DUPLICATE, [a, b], float(score),
                         {"matching_fields": ["title~loose"],
                          "titles": [a.title, b.title],
                          "difference_fields": _diff_fields(a, b)})

    db.commit()
    return stats


def _diff_fields(a, b) -> list[str]:
    diffs = []
    for attr in ("vendor", "product_type", "handle"):
        if _norm(getattr(a, attr)) != _norm(getattr(b, attr)):
            diffs.append(attr)
    return diffs


def _pick_master(members: list) -> uuid.UUID:
    """Recommend the product with the richest content as master."""
    def richness(m) -> tuple:
        return (len(strip_html(m.body_html) or ""), len(m.title or ""), str(m.id))
    return max(members, key=richness).id


def _load_resolved_pairs(db: Session, store_id) -> set[tuple[str, str]]:
    q = (
        select(DuplicateGroupItem.group_id, DuplicateGroupItem.product_id)
        .join(DuplicateGroup, DuplicateGroup.id == DuplicateGroupItem.group_id)
        .where(DuplicateGroup.resolution != DuplicateResolution.UNRESOLVED)
    )
    if store_id:
        q = q.where(DuplicateGroup.store_id == store_id)
    groups: dict = defaultdict(list)
    for gid, pid in db.execute(q):
        groups[gid].append(str(pid))
    pairs: set[tuple[str, str]] = set()
    for ids in groups.values():
        ids.sort()
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pairs.add((a, b))
    return pairs


def build_merge_suggestion(db: Session, group: DuplicateGroup) -> MergeSuggestion:
    """Create (or refresh) a reviewable merge plan with full rollback snapshots."""
    products = db.scalars(
        select(Product).where(Product.id.in_([i.product_id for i in group.items]))
    ).all()
    master = next(
        (p for p in products if p.id == group.recommended_master_id), products[0]
    )
    others = [p for p in products if p.id != master.id]

    def snapshot(p: Product) -> dict:
        return {
            "id": str(p.id), "title": p.title, "body_html": p.body_html,
            "handle": p.handle, "tags": p.tags, "seo_title": p.seo_title,
            "seo_description": p.seo_description,
            "variants": [
                {"id": str(v.id), "sku": v.sku, "options":
                 [v.option1, v.option2, v.option3], "price": v.price}
                for v in p.variants
            ],
        }

    def best(field: str) -> dict:
        candidates = [(p, getattr(p, field) or "") for p in products]
        winner = max(candidates, key=lambda c: len(strip_html(c[1]) if field == "body_html" else c[1]))
        return {"value": winner[1] or None, "from_product_id": str(winner[0].id)}

    plan = {
        "master_product_id": str(master.id),
        "merged_content": {
            "title": best("title"),
            "body_html": best("body_html"),
            "seo_title": best("seo_title"),
            "seo_description": best("seo_description"),
            "tags": {
                "value": sorted({t for p in products for t in (p.tags or [])}),
                "from_product_id": None,
            },
        },
        "variant_moves": [
            {
                "from_product_id": str(p.id),
                "variant_ids": [str(v.id) for v in p.variants],
            }
            for p in others
        ],
        "products_to_archive": [str(p.id) for p in others],
    }

    suggestion = group.merge_suggestion
    if suggestion is None:
        suggestion = MergeSuggestion(group_id=group.id)
        db.add(suggestion)
    suggestion.master_product_id = master.id
    suggestion.plan = plan
    suggestion.rollback_data = {"snapshots": [snapshot(p) for p in products]}
    suggestion.status = "proposed"
    db.flush()
    return suggestion
