"""Shopify → local product synchronization (spec §6A, §19).

Full sync uses Bulk Operations: one bulkOperationRunQuery exports every
product/variant/image/metafield as JSONL, which we stream-download and upsert
in chunks — no per-product requests, works at 100k+ products.

Incremental sync uses cursor pagination filtered by updated_at, resumable via
the stored sync_cursor.
"""
from __future__ import annotations

import json
import tempfile
import uuid
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import decrypt_secret
from app.models.enums import ProductSource, SyncStatus
from app.models.product import Product, ProductImage, ProductMetafield, ProductVariant
from app.models.store import ShopifyConnection
from app.services.shopify.client import ShopifyClient, ShopifyError
from app.services.shopify import queries

logger = get_logger(__name__)

UPSERT_CHUNK = 1000


def client_for(connection: ShopifyConnection) -> ShopifyClient:
    return ShopifyClient(
        connection.shop_domain,
        decrypt_secret(connection.access_token_encrypted),
        connection.api_version,
    )


def start_bulk_sync(db: Session, connection: ShopifyConnection) -> str:
    """Kick off the bulk export. Returns the bulk operation GID."""
    client = client_for(connection)
    data = client.execute(queries.BULK_OPERATION_RUN,
                          {"query": queries.BULK_PRODUCTS_QUERY})
    payload = data.get("bulkOperationRunQuery") or {}
    errors = payload.get("userErrors") or []
    if errors:
        # An already-running operation is resumable — reuse it.
        current = client.execute(queries.CURRENT_BULK_OPERATION).get("currentBulkOperation")
        if current and current.get("status") in ("CREATED", "RUNNING"):
            gid = current["id"]
        else:
            raise ShopifyError("; ".join(e["message"] for e in errors))
    else:
        gid = payload["bulkOperation"]["id"]

    connection.current_bulk_operation_gid = gid
    connection.sync_status = SyncStatus.SYNCING
    connection.sync_error = None
    db.flush()
    return gid


def poll_bulk_operation(connection: ShopifyConnection) -> dict:
    client = client_for(connection)
    node = client.execute(
        queries.BULK_OPERATION_BY_ID, {"id": connection.current_bulk_operation_gid}
    ).get("node") or {}
    return node


def ingest_bulk_jsonl(db: Session, connection: ShopifyConnection, url: str) -> int:
    """Stream-download the JSONL result and upsert products in chunks.

    JSONL layout: parent product lines followed by child lines carrying
    __parentId (variants, media, metafields).
    """
    store_id = connection.store_id
    count = 0
    with tempfile.NamedTemporaryFile(mode="w+b", suffix=".jsonl") as tmp:
        with httpx.stream("GET", url, timeout=300, follow_redirects=True) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(1 << 20):
                tmp.write(chunk)
        tmp.flush()
        tmp.seek(0)

        current: dict | None = None
        batch: list[dict] = []

        def flush() -> None:
            nonlocal count
            if not batch:
                return
            _upsert_products(db, store_id, batch)
            count += len(batch)
            batch.clear()
            db.commit()

        for line_bytes in tmp:
            line = line_bytes.decode("utf-8").strip()
            if not line:
                continue
            obj = json.loads(line)
            parent_id = obj.get("__parentId")
            if parent_id is None and str(obj.get("id", "")).find("/Product/") >= 0:
                if current:
                    batch.append(current)
                    if len(batch) >= UPSERT_CHUNK:
                        flush()
                current = {**obj, "variants": [], "images": [], "metafields": []}
            elif current is not None and parent_id == current.get("id"):
                if "sku" in obj or "/ProductVariant/" in str(obj.get("id", "")):
                    current["variants"].append(obj)
                elif "image" in obj or "/MediaImage/" in str(obj.get("id", "")):
                    current["images"].append(obj)
                elif "namespace" in obj:
                    current["metafields"].append(obj)
        if current:
            batch.append(current)
        flush()

    connection.products_synced = count
    connection.sync_status = SyncStatus.SYNCED
    connection.last_full_sync_at = datetime.now(UTC)
    connection.current_bulk_operation_gid = None
    db.commit()
    return count


def incremental_sync(db: Session, connection: ShopifyConnection, since: datetime) -> int:
    client = client_for(connection)
    cursor = connection.sync_cursor
    query_filter = f"updated_at:>{since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    count = 0
    while True:
        data = client.execute(
            queries.PRODUCTS_INCREMENTAL, {"query": query_filter, "cursor": cursor}
        )
        products = data.get("products") or {}
        edges = products.get("edges") or []
        batch = []
        for edge in edges:
            node = edge["node"]
            batch.append({
                **node,
                "variants": [e["node"] for e in (node.get("variants") or {}).get("edges", [])],
                "images": [e["node"] for e in (node.get("media") or {}).get("edges", [])
                           if e.get("node")],
                "metafields": [],
            })
        if batch:
            _upsert_products(db, connection.store_id, batch)
            count += len(batch)
        page = products.get("pageInfo") or {}
        cursor = page.get("endCursor")
        connection.sync_cursor = cursor  # resumable checkpoint
        db.commit()
        if not page.get("hasNextPage"):
            break
    connection.sync_cursor = None
    connection.last_incremental_sync_at = datetime.now(UTC)
    connection.sync_status = SyncStatus.SYNCED
    db.commit()
    return count


def _upsert_products(db: Session, store_id: uuid.UUID, nodes: list[dict]) -> None:
    gids = [n["id"] for n in nodes]
    existing = {
        p.shopify_gid: p
        for p in db.scalars(
            select(Product).where(
                Product.store_id == store_id, Product.shopify_gid.in_(gids)
            )
        )
    }
    for node in nodes:
        product = existing.get(node["id"])
        if product is None:
            product = Product(store_id=store_id, shopify_gid=node["id"],
                              source=ProductSource.SHOPIFY)
            db.add(product)
        _apply_node(db, product, node)
    db.flush()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _apply_node(db: Session, product: Product, node: dict) -> None:
    product.handle = node.get("handle")
    product.title = node.get("title")
    product.body_html = node.get("descriptionHtml")
    product.vendor = node.get("vendor")
    product.brand = product.brand or node.get("vendor")
    product.product_type = node.get("productType")
    category = node.get("category") or {}
    product.category = category.get("fullName")
    product.tags = node.get("tags") or []
    product.status = (node.get("status") or "").lower() or None
    product.published = bool(node.get("publishedAt"))
    product.options = node.get("options") or []
    seo = node.get("seo") or {}
    product.seo_title = seo.get("title")
    product.seo_description = seo.get("description")
    product.shopify_created_at = _parse_dt(node.get("createdAt"))
    product.shopify_updated_at = _parse_dt(node.get("updatedAt"))
    product.sync_status = SyncStatus.SYNCED
    product.last_synced_at = datetime.now(UTC)
    db.flush()

    # Replace children wholesale — Shopify is the source of truth for them.
    if product.id:
        db.query(ProductVariant).filter(ProductVariant.product_id == product.id).delete()
        db.query(ProductImage).filter(ProductImage.product_id == product.id).delete()
        db.query(ProductMetafield).filter(ProductMetafield.product_id == product.id).delete()

    for i, v in enumerate(node.get("variants") or []):
        opts = {o["name"]: o["value"] for o in (v.get("selectedOptions") or [])}
        opt_values = list(opts.values())
        db.add(ProductVariant(
            product_id=product.id,
            shopify_gid=v.get("id"),
            position=v.get("position") or i + 1,
            sku=v.get("sku"),
            barcode=v.get("barcode"),
            price=str(v["price"]) if v.get("price") is not None else None,
            compare_at_price=str(v["compareAtPrice"]) if v.get("compareAtPrice") is not None else None,
            option1=opt_values[0] if len(opt_values) > 0 else None,
            option2=opt_values[1] if len(opt_values) > 1 else None,
            option3=opt_values[2] if len(opt_values) > 2 else None,
            inventory_quantity=v.get("inventoryQuantity"),
            inventory_policy=(v.get("inventoryPolicy") or "").lower() or None,
            taxable=v.get("taxable"),
            raw=v,
        ))
    for i, m in enumerate(node.get("images") or []):
        image = m.get("image") or {}
        if not image.get("url"):
            continue
        db.add(ProductImage(
            product_id=product.id,
            shopify_gid=m.get("id"),
            src=image["url"],
            position=i + 1,
            alt_text=image.get("altText"),
            width=image.get("width"),
            height=image.get("height"),
        ))
    for mf in node.get("metafields") or []:
        db.add(ProductMetafield(
            product_id=product.id,
            shopify_gid=mf.get("id"),
            namespace=mf.get("namespace") or "",
            key=mf.get("key") or "",
            value=mf.get("value"),
            value_type=mf.get("type"),
        ))
