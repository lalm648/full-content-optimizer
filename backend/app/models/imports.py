import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin
from app.models.enums import JobStatus


class ImportFile(UUIDMixin, TimestampMixin, Base):
    """One uploaded CSV/XLSX. The stored file is immutable — never rewritten."""
    __tablename__ = "import_files"

    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL")
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    original_filename: Mapped[str] = mapped_column(String(512))
    storage_path: Mapped[str] = mapped_column(String(1024))  # read-only original
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(100))

    # Detected structure
    encoding: Mapped[str | None] = mapped_column(String(30))
    has_bom: Mapped[bool] = mapped_column(Boolean, default=False)
    delimiter: Mapped[str | None] = mapped_column(String(5))
    quote_char: Mapped[str | None] = mapped_column(String(5))
    line_ending: Mapped[str | None] = mapped_column(String(10))
    header_row_index: Mapped[int | None] = mapped_column(Integer)
    columns: Mapped[list | None] = mapped_column(JSONB)          # original order
    is_shopify_format: Mapped[bool] = mapped_column(Boolean, default=False)
    handle_column: Mapped[str | None] = mapped_column(String(255))
    sku_column: Mapped[str | None] = mapped_column(String(255))
    detection_report: Mapped[dict | None] = mapped_column(JSONB)


class ImportBatch(UUIDMixin, TimestampMixin, Base):
    """One parse run of an ImportFile (or one Shopify sync run)."""
    __tablename__ = "import_batches"

    import_file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_files.id", ondelete="CASCADE"), index=True
    )
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(String(20))  # csv | shopify
    status: Mapped[str] = mapped_column(String(30), default=JobStatus.PENDING, index=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, default=0)
    total_products: Mapped[int] = mapped_column(Integer, default=0)
    total_variants: Mapped[int] = mapped_column(Integer, default=0)
    total_images: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list | None] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    celery_task_id: Mapped[str | None] = mapped_column(String(64))


class ImportRow(UUIDMixin, Base):
    """Byte-faithful copy of every original CSV row, in original order.

    Exports replay these rows and overlay only approved cells, which is what
    guarantees untouched columns/rows survive a round-trip unchanged.
    """
    __tablename__ = "import_rows"

    import_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_files.id", ondelete="CASCADE"), index=True
    )
    row_index: Mapped[int] = mapped_column(Integer, index=True)  # 0-based, data rows
    row_kind: Mapped[str] = mapped_column(String(20))            # RowKind
    handle: Mapped[str | None] = mapped_column(String(512), index=True)
    sku: Mapped[str | None] = mapped_column(String(255), index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), index=True
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("product_variants.id", ondelete="SET NULL")
    )
    raw_row: Mapped[dict] = mapped_column(JSONB)  # {original column -> original cell string}

    __table_args__ = ()
