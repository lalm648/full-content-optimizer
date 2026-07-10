import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDMixin
from app.models.enums import SyncStatus


class Store(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "stores"

    name: Mapped[str] = mapped_column(String(255))
    platform: Mapped[str] = mapped_column(String(50), default="shopify")
    default_language: Mapped[str] = mapped_column(String(10), default="en")
    default_market: Mapped[str] = mapped_column(String(50), default="US")
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    shopify_connection: Mapped["ShopifyConnection | None"] = relationship(
        back_populates="store", uselist=False, lazy="selectin"
    )


class ShopifyConnection(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "shopify_connections"

    store_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), unique=True
    )
    shop_domain: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    access_token_encrypted: Mapped[str] = mapped_column(Text)
    api_version: Mapped[str] = mapped_column(String(20), default="2025-04")
    scopes: Mapped[str] = mapped_column(Text, default="")
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    is_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    last_connection_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connection_error: Mapped[str | None] = mapped_column(Text)

    sync_status: Mapped[str] = mapped_column(String(30), default=SyncStatus.NEVER_SYNCED)
    last_full_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_incremental_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_cursor: Mapped[str | None] = mapped_column(Text)  # resume point
    current_bulk_operation_gid: Mapped[str | None] = mapped_column(String(255))
    sync_error: Mapped[str | None] = mapped_column(Text)
    products_synced: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_sync_cron: Mapped[str | None] = mapped_column(String(100))

    store: Mapped[Store] = relationship(back_populates="shopify_connection")
