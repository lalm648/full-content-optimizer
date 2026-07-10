"""Push approved fields to Shopify with verification and rollback data (spec §19).

Workflow per product: build productUpdate input from APPROVED fields only →
mutate → re-fetch → compare → mark UPDATED_IN_SHOPIFY or SHOPIFY_UPDATE_FAILED.
Handle changes additionally create URL redirects.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.enums import FieldStatus
from app.models.generation import GeneratedField
from app.models.jobs import HandleChange
from app.models.product import Product, ProductContentVersion
from app.models.store import ShopifyConnection
from app.services.activity import log_activity_sync
from app.services.shopify import queries
from app.services.shopify.client import ShopifyError
from app.services.shopify.sync import client_for

logger = get_logger(__name__)

PUSHABLE_STATUSES = (FieldStatus.APPROVED, FieldStatus.READY_FOR_SHOPIFY,
                     FieldStatus.SHOPIFY_UPDATE_QUEUED)

FIELD_TO_INPUT = {
    "title": "title",
    "description": "descriptionHtml",
    "product_type": "productType",
    "handle": "handle",
}


def check_handle_available(connection: ShopifyConnection, handle: str,
                           own_gid: str | None) -> bool:
    client = client_for(connection)
    node = client.execute(queries.PRODUCT_BY_HANDLE, {"handle": handle}).get("productByHandle")
    return node is None or node.get("id") == own_gid


def push_product_fields(
    db: Session,
    connection: ShopifyConnection,
    product: Product,
    fields: list[GeneratedField],
    user_id=None,
) -> dict:
    """Push one product's approved fields. Returns a result record."""
    fields = [f for f in fields if f.status in PUSHABLE_STATUSES]
    if not fields:
        return {"product_id": str(product.id), "status": "skipped",
                "reason": "no approved fields"}
    if not product.shopify_gid:
        for f in fields:
            f.status = FieldStatus.SHOPIFY_UPDATE_FAILED
        return {"product_id": str(product.id), "status": "failed",
                "reason": "product has no Shopify GID"}

    client = client_for(connection)
    input_payload: dict = {"id": product.shopify_gid}
    seo_payload: dict = {}
    alt_updates: list[GeneratedField] = []
    handle_field: GeneratedField | None = None

    for f in fields:
        value = f.edited_value if f.edited_value is not None else f.generated_value
        if value is None:
            continue
        if f.field_name in FIELD_TO_INPUT:
            input_payload[FIELD_TO_INPUT[f.field_name]] = value
            if f.field_name == "handle":
                handle_field = f
        elif f.field_name == "seo_title":
            seo_payload["title"] = value
        elif f.field_name == "meta_description":
            seo_payload["description"] = value
        elif f.field_name == "tags":
            try:
                input_payload["tags"] = json.loads(value)
            except json.JSONDecodeError:
                input_payload["tags"] = [t.strip() for t in value.split(",") if t.strip()]
        elif f.field_name == "image_alt_text":
            alt_updates.append(f)
    if seo_payload:
        input_payload["seo"] = seo_payload

    old_handle = product.handle

    # Handle safety: collision check before mutating (spec §17)
    if handle_field:
        new_handle = input_payload["handle"]
        if not check_handle_available(connection, new_handle, product.shopify_gid):
            handle_field.status = FieldStatus.SHOPIFY_UPDATE_FAILED
            db.flush()
            return {"product_id": str(product.id), "status": "failed",
                    "reason": f"handle '{new_handle}' already exists in Shopify"}

    try:
        data = client.execute(queries.PRODUCT_UPDATE, {"input": input_payload})
    except ShopifyError as exc:
        for f in fields:
            f.status = FieldStatus.SHOPIFY_UPDATE_FAILED
        db.flush()
        return {"product_id": str(product.id), "status": "failed", "reason": str(exc)}

    payload = data.get("productUpdate") or {}
    user_errors = payload.get("userErrors") or []
    if user_errors:
        for f in fields:
            f.status = FieldStatus.SHOPIFY_UPDATE_FAILED
        db.flush()
        return {"product_id": str(product.id), "status": "failed",
                "reason": "; ".join(e["message"] for e in user_errors)}

    # ALT text via media update
    if alt_updates and product.images:
        media_input = []
        for f in alt_updates:
            image = next((img for img in product.images if img.id == f.image_id), None)
            target = image or (product.images[0] if product.images else None)
            if target and target.shopify_gid:
                media_input.append({
                    "id": target.shopify_gid,
                    "alt": f.edited_value or f.generated_value,
                })
        if media_input:
            try:
                media_data = client.execute(queries.MEDIA_UPDATE, {
                    "productId": product.shopify_gid, "media": media_input,
                })
                media_errors = (media_data.get("productUpdateMedia") or {}).get(
                    "mediaUserErrors") or []
                if media_errors:
                    for f in alt_updates:
                        f.status = FieldStatus.SHOPIFY_UPDATE_FAILED
            except ShopifyError:
                for f in alt_updates:
                    f.status = FieldStatus.SHOPIFY_UPDATE_FAILED

    # ── Verify: re-fetch and compare (spec §19 steps 9–11) ─────────────────
    verify = client.execute(queries.PRODUCT_BY_ID, {"id": product.shopify_gid}).get(
        "product") or {}
    verify_map = {
        "title": verify.get("title"),
        "description": verify.get("descriptionHtml"),
        "product_type": verify.get("productType"),
        "handle": verify.get("handle"),
        "seo_title": (verify.get("seo") or {}).get("title"),
        "meta_description": (verify.get("seo") or {}).get("description"),
        "tags": verify.get("tags"),
    }
    now = datetime.now(UTC)
    results = []
    for f in fields:
        if f.status == FieldStatus.SHOPIFY_UPDATE_FAILED:
            results.append({"field": f.field_name, "ok": False})
            continue
        pushed_value = f.edited_value if f.edited_value is not None else f.generated_value
        remote = verify_map.get(f.field_name)
        if f.field_name == "tags" and isinstance(remote, list):
            try:
                ok = sorted(json.loads(pushed_value)) == sorted(remote)
            except (json.JSONDecodeError, TypeError):
                ok = False
        elif f.field_name == "image_alt_text":
            ok = True  # verified via media response above
        else:
            ok = _normalize(remote) == _normalize(pushed_value)
        f.status = FieldStatus.UPDATED_IN_SHOPIFY if ok else FieldStatus.SHOPIFY_UPDATE_FAILED
        if ok:
            _apply_locally(db, product, f, user_id)
        results.append({"field": f.field_name, "ok": ok})
        log_activity_sync(
            db, "shopify_field_pushed",
            user_id=user_id, entity_type="generated_field", entity_id=f.id,
            product_id=product.id, field_name=f.field_name,
            original_value=f.original_value, new_value=pushed_value,
            approval_state=f.status, sync_result="success" if ok else "mismatch",
        )

    # Redirect for handle changes (after successful push)
    if handle_field and handle_field.status == FieldStatus.UPDATED_IN_SHOPIFY and old_handle:
        change = db.scalars(
            select(HandleChange).where(
                HandleChange.generated_field_id == handle_field.id)
        ).first()
        if change is None:
            change = HandleChange(
                product_id=product.id, generated_field_id=handle_field.id,
                old_handle=old_handle, new_handle=product.handle,
                collision_checked=True,
            )
            db.add(change)
        change.status = "pushed"
        change.pushed_at = now
        if change.redirect_requested:
            try:
                redirect_data = client.execute(queries.URL_REDIRECT_CREATE, {
                    "urlRedirect": {"path": f"/products/{old_handle}",
                                    "target": f"/products/{product.handle}"},
                })
                redirect = (redirect_data.get("urlRedirectCreate") or {}).get("urlRedirect")
                if redirect:
                    change.redirect_created = True
                    change.redirect_gid = redirect["id"]
            except ShopifyError as exc:
                logger.warning("redirect_create_failed", product_id=str(product.id),
                               error=str(exc))

    db.flush()
    failed = [r for r in results if not r["ok"]]
    return {
        "product_id": str(product.id),
        "status": "failed" if failed and len(failed) == len(results)
        else ("partial" if failed else "success"),
        "fields": results,
        "verified_at": now.isoformat(),
    }


def _normalize(value) -> str:
    return " ".join(str(value or "").split())


def _apply_locally(db: Session, product: Product, f: GeneratedField, user_id) -> None:
    """Mirror the verified Shopify value into the local product + version history."""
    value = f.edited_value if f.edited_value is not None else f.generated_value
    attr_map = {
        "title": "title", "description": "body_html", "seo_title": "seo_title",
        "meta_description": "seo_description", "handle": "handle",
        "product_type": "product_type", "category": "category",
    }
    attr = attr_map.get(f.field_name)
    if attr:
        setattr(product, attr, value)
    elif f.field_name == "tags":
        try:
            product.tags = json.loads(value)
        except json.JSONDecodeError:
            pass
    elif f.field_name == "image_alt_text" and product.images:
        target = next((img for img in product.images if img.id == f.image_id),
                      product.images[0])
        target.alt_text = value

    latest = db.scalars(
        select(ProductContentVersion)
        .where(ProductContentVersion.product_id == product.id,
               ProductContentVersion.field_name == f.field_name)
        .order_by(ProductContentVersion.version.desc())
    ).first()
    db.add(ProductContentVersion(
        product_id=product.id,
        field_name=f.field_name,
        value=value,
        version=(latest.version + 1) if latest else 1,
        source="generation",
        generated_field_id=f.id,
        created_by=user_id,
    ))
