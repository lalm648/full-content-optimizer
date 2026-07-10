"""Stores + Shopify connections (tokens encrypted at rest, never returned)."""
import hashlib
import hmac
import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, require_permission
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.models.enums import SyncStatus
from app.models.product import Product
from app.models.store import ShopifyConnection, Store
from app.services.activity import log_activity
from app.services.shopify.client import ShopifyClient, ShopifyError
from app.workers.dispatch import dispatch

router = APIRouter(prefix="/api/stores", tags=["stores"])


def _serialize_store(store: Store, product_count: int = 0) -> dict:
    conn = store.shopify_connection
    return {
        "id": str(store.id),
        "name": store.name,
        "platform": store.platform,
        "default_language": store.default_language,
        "default_market": store.default_market,
        "is_active": store.is_active,
        "product_count": product_count,
        "shopify": None if conn is None else {
            "id": str(conn.id),
            "shop_domain": conn.shop_domain,
            "api_version": conn.api_version,
            "is_connected": conn.is_connected,
            "connection_error": conn.connection_error,
            "sync_status": conn.sync_status,
            "products_synced": conn.products_synced,
            "last_full_sync_at": conn.last_full_sync_at.isoformat() if conn.last_full_sync_at else None,
            "last_incremental_sync_at": conn.last_incremental_sync_at.isoformat() if conn.last_incremental_sync_at else None,
            "sync_error": conn.sync_error,
            "scheduled_sync": conn.scheduled_sync_cron,
            "token_preview": mask_secret(decrypt_secret(conn.access_token_encrypted))
            if conn.access_token_encrypted else None,
        },
    }


@router.get("", dependencies=[require_permission("products.read")])
async def list_stores(db: DB):
    stores = (await db.scalars(select(Store).order_by(Store.created_at))).all()
    counts = dict((await db.execute(
        select(Product.store_id, func.count()).where(
            Product.is_deleted.is_(False), Product.store_id.isnot(None)
        ).group_by(Product.store_id)
    )).all())
    return [_serialize_store(s, counts.get(s.id, 0)) for s in stores]


class StoreCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    default_language: str = "en"
    default_market: str = "US"


@router.post("", status_code=201, dependencies=[require_permission("stores.manage")])
async def create_store(body: StoreCreate, db: DB, user: CurrentUser):
    store = Store(name=body.name, default_language=body.default_language,
                  default_market=body.default_market)
    db.add(store)
    await db.flush()
    await log_activity(db, "store_created", user_id=user.id, user_email=user.email,
                       entity_type="store", entity_id=store.id, new_value=body.name)
    await db.commit()
    return _serialize_store(store)


class ShopifyConnectRequest(BaseModel):
    shop_domain: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9-]*\.myshopify\.com$")
    access_token: str = Field(min_length=10, max_length=512)
    api_version: str | None = None
    scheduled_sync: str | None = Field(default=None, pattern="^(hourly|daily|weekly)$")


@router.post("/{store_id}/shopify/connect",
             dependencies=[require_permission("stores.manage")])
async def connect_shopify(store_id: uuid.UUID, body: ShopifyConnectRequest,
                          db: DB, user: CurrentUser):
    store = await db.get(Store, store_id)
    if store is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Store not found")

    # Validate credentials against Shopify before persisting
    client = ShopifyClient(body.shop_domain, body.access_token, body.api_version)
    try:
        shop = client.verify_connection()
    except ShopifyError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Shopify connection failed: {exc}")

    conn = store.shopify_connection
    if conn is None:
        conn = ShopifyConnection(store_id=store.id, shop_domain=body.shop_domain,
                                 access_token_encrypted="")
        db.add(conn)
    conn.shop_domain = body.shop_domain
    conn.access_token_encrypted = encrypt_secret(body.access_token)
    if body.api_version:
        conn.api_version = body.api_version
    conn.is_connected = True
    conn.connection_error = None
    conn.scheduled_sync_cron = body.scheduled_sync
    await log_activity(db, "shopify_connected", user_id=user.id, user_email=user.email,
                       entity_type="shopify_connection", entity_id=store.id,
                       new_value=body.shop_domain,
                       detail={"shop_name": shop.get("name")})
    await db.commit()
    return {"ok": True, "shop": shop}


@router.post("/{store_id}/shopify/sync/full", status_code=202,
             dependencies=[require_permission("shopify.sync")])
async def trigger_full_sync(store_id: uuid.UUID, db: DB, user: CurrentUser):
    conn = (await db.scalars(
        select(ShopifyConnection).where(ShopifyConnection.store_id == store_id)
    )).first()
    if conn is None or not conn.is_connected:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Store is not connected to Shopify")
    if conn.sync_status == SyncStatus.SYNCING:
        return {"detail": "sync already running",
                "bulk_operation": conn.current_bulk_operation_gid}
    await log_activity(db, "shopify_full_sync_requested", user_id=user.id,
                       user_email=user.email, entity_type="shopify_connection",
                       entity_id=conn.id)
    await db.commit()
    from app.workers.tasks.shopify_sync import start_full_sync
    dispatch(start_full_sync, str(conn.id))
    return {"detail": "full sync started"}


@router.post("/{store_id}/shopify/sync/incremental", status_code=202,
             dependencies=[require_permission("shopify.sync")])
async def trigger_incremental_sync(store_id: uuid.UUID, db: DB, user: CurrentUser):
    conn = (await db.scalars(
        select(ShopifyConnection).where(ShopifyConnection.store_id == store_id)
    )).first()
    if conn is None or not conn.is_connected:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Store is not connected to Shopify")
    from app.workers.tasks.shopify_sync import run_incremental_sync
    dispatch(run_incremental_sync, str(conn.id))
    return {"detail": "incremental sync started"}


@router.post("/{store_id}/shopify/test", dependencies=[require_permission("stores.manage")])
async def test_connection(store_id: uuid.UUID, db: DB):
    conn = (await db.scalars(
        select(ShopifyConnection).where(ShopifyConnection.store_id == store_id)
    )).first()
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No Shopify connection")
    client = ShopifyClient(conn.shop_domain,
                           decrypt_secret(conn.access_token_encrypted),
                           conn.api_version)
    try:
        shop = client.verify_connection()
        conn.is_connected = True
        conn.connection_error = None
        await db.commit()
        return {"ok": True, "shop": shop}
    except ShopifyError as exc:
        conn.is_connected = False
        conn.connection_error = str(exc)
        await db.commit()
        return {"ok": False, "error": str(exc)}


# ── Webhooks (HMAC-verified; no auth dependency — Shopify calls this) ───────
webhook_router = APIRouter(prefix="/api/shopify", tags=["shopify-webhooks"])


@webhook_router.post("/webhooks/{topic}")
async def shopify_webhook(topic: str, request: Request, db: DB):
    raw = await request.body()
    hmac_header = request.headers.get("x-shopify-hmac-sha256", "")
    shop_domain = request.headers.get("x-shopify-shop-domain", "")

    conn = (await db.scalars(
        select(ShopifyConnection).where(ShopifyConnection.shop_domain == shop_domain)
    )).first()
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown shop")

    secret = None
    if conn.webhook_secret_encrypted:
        secret = decrypt_secret(conn.webhook_secret_encrypted)
    else:
        from app.core.config import settings as app_settings
        secret = app_settings.shopify_webhook_secret or None
    if secret:
        import base64
        digest = base64.b64encode(
            hmac.new(secret.encode(), raw, hashlib.sha256).digest()
        ).decode()
        if not hmac.compare_digest(digest, hmac_header):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "HMAC verification failed")
    else:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "No webhook secret configured; rejecting webhook")

    if topic in ("products-update", "products-create", "products-delete"):
        # Cheap + safe: mark for incremental sync rather than parsing payloads
        from app.workers.tasks.shopify_sync import run_incremental_sync
        dispatch(run_incremental_sync, str(conn.id))
    return {"ok": True}
