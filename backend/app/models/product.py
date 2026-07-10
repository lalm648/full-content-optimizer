import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDMixin, utcnow
from app.models.enums import FieldStatus, ProductSource, SyncStatus


class Product(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "products"

    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), index=True
    )
    import_file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_files.id", ondelete="SET NULL"), index=True
    )
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(String(20), default=ProductSource.MANUAL, index=True)

    shopify_gid: Mapped[str | None] = mapped_column(String(255), index=True)
    handle: Mapped[str | None] = mapped_column(String(512), index=True)
    title: Mapped[str | None] = mapped_column(Text)
    body_html: Mapped[str | None] = mapped_column(Text)
    vendor: Mapped[str | None] = mapped_column(String(255), index=True)
    brand: Mapped[str | None] = mapped_column(String(255), index=True)
    product_type: Mapped[str | None] = mapped_column(String(255), index=True)
    category: Mapped[str | None] = mapped_column(String(512))
    tags: Mapped[list | None] = mapped_column(JSONB)
    status: Mapped[str | None] = mapped_column(String(30), index=True)  # active/draft/archived
    published: Mapped[bool | None] = mapped_column(Boolean)
    collections: Mapped[list | None] = mapped_column(JSONB)
    options: Mapped[list | None] = mapped_column(JSONB)

    seo_title: Mapped[str | None] = mapped_column(Text)
    seo_description: Mapped[str | None] = mapped_column(Text)

    # Structured facts (manual entry / extracted) the AI may rely on
    facts: Mapped[dict | None] = mapped_column(JSONB)  # color, material, size, gender, features…
    keywords: Mapped[list | None] = mapped_column(JSONB)
    locked_fields: Mapped[list | None] = mapped_column(JSONB)  # field names AI must not touch

    shopify_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shopify_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_status: Mapped[str] = mapped_column(String(30), default=SyncStatus.NEVER_SYNCED)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    content_status: Mapped[str] = mapped_column(
        String(40), default=FieldStatus.IMPORTED, index=True
    )

    # Audit scores (denormalized from latest ContentAudit for fast filtering)
    content_score: Mapped[float | None] = mapped_column(Float, index=True)
    seo_score: Mapped[float | None] = mapped_column(Float)
    completeness_score: Mapped[float | None] = mapped_column(Float)
    uniqueness_score: Mapped[float | None] = mapped_column(Float)
    readability_score: Mapped[float | None] = mapped_column(Float)
    conversion_score: Mapped[float | None] = mapped_column(Float)
    technical_score: Mapped[float | None] = mapped_column(Float)
    image_score: Mapped[float | None] = mapped_column(Float)
    last_audited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    variants: Mapped[list["ProductVariant"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", lazy="selectin",
        order_by="ProductVariant.position",
    )
    images: Mapped[list["ProductImage"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", lazy="selectin",
        order_by="ProductImage.position",
    )

    __table_args__ = (
        UniqueConstraint("store_id", "shopify_gid", name="uq_products_store_shopify_gid"),
        Index("ix_products_store_handle", "store_id", "handle"),
        Index("ix_products_title_prefix", "title", postgresql_ops={"title": "text_pattern_ops"}),
    )


class ProductVariant(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "product_variants"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    shopify_gid: Mapped[str | None] = mapped_column(String(255), index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    sku: Mapped[str | None] = mapped_column(String(255), index=True)
    barcode: Mapped[str | None] = mapped_column(String(255), index=True)
    # Prices as strings: preserve exact CSV formatting (no float drift, no lost zeros)
    price: Mapped[str | None] = mapped_column(String(50))
    compare_at_price: Mapped[str | None] = mapped_column(String(50))
    option1: Mapped[str | None] = mapped_column(String(255))
    option2: Mapped[str | None] = mapped_column(String(255))
    option3: Mapped[str | None] = mapped_column(String(255))
    inventory_quantity: Mapped[int | None] = mapped_column(Integer)
    inventory_policy: Mapped[str | None] = mapped_column(String(30))
    weight: Mapped[str | None] = mapped_column(String(50))
    weight_unit: Mapped[str | None] = mapped_column(String(10))
    requires_shipping: Mapped[bool | None] = mapped_column(Boolean)
    taxable: Mapped[bool | None] = mapped_column(Boolean)
    raw: Mapped[dict | None] = mapped_column(JSONB)

    product: Mapped[Product] = relationship(back_populates="variants")


class ProductImage(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "product_images"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    shopify_gid: Mapped[str | None] = mapped_column(String(255))
    src: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=1)
    alt_text: Mapped[str | None] = mapped_column(Text)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    variant_ids: Mapped[list | None] = mapped_column(JSONB)
    analysis: Mapped[dict | None] = mapped_column(JSONB)  # AI image analysis result
    analysis_status: Mapped[str | None] = mapped_column(String(30))

    product: Mapped[Product] = relationship(back_populates="images")


class ProductOption(UUIDMixin, Base):
    __tablename__ = "product_options"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    position: Mapped[int] = mapped_column(Integer, default=1)
    values: Mapped[list | None] = mapped_column(JSONB)


class ProductMetafield(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "product_metafields"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    shopify_gid: Mapped[str | None] = mapped_column(String(255))
    namespace: Mapped[str] = mapped_column(String(255))
    key: Mapped[str] = mapped_column(String(255))
    value: Mapped[str | None] = mapped_column(Text)
    value_type: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        UniqueConstraint("product_id", "namespace", "key", name="uq_metafield_ns_key"),
    )


class ProductContentVersion(UUIDMixin, Base):
    """Append-only field history. Rollback = writing a new version with old payload."""
    __tablename__ = "product_content_versions"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    field_name: Mapped[str] = mapped_column(String(50), index=True)
    value: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(30))  # import | generation | manual | rollback | shopify
    generated_field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_fields.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False, default=utcnow
    )

    __table_args__ = (
        UniqueConstraint("product_id", "field_name", "version", name="uq_content_version"),
    )
