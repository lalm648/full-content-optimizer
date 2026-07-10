import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin
from app.models.enums import ExportStatus, JobStatus


class ShopifyUpdateJob(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "shopify_update_jobs"

    store_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(30), default=JobStatus.PENDING, index=True)
    generated_field_ids: Mapped[list] = mapped_column(JSONB)  # approved fields to push
    product_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[list | None] = mapped_column(JSONB)  # per-product: response, verified, timestamp
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    celery_task_id: Mapped[str | None] = mapped_column(String(64))


class ExportJob(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "export_jobs"

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    import_file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_files.id", ondelete="SET NULL"), index=True
    )
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), index=True
    )
    export_kind: Mapped[str] = mapped_column(String(30))  # csv_replay | shopify_csv | selection_csv
    options: Mapped[dict] = mapped_column(JSONB, default=dict)  # product filter, field allowlist…
    status: Mapped[str] = mapped_column(String(30), default=ExportStatus.PENDING, index=True)
    output_path: Mapped[str | None] = mapped_column(String(1024))
    output_filename: Mapped[str | None] = mapped_column(String(512))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    product_count: Mapped[int] = mapped_column(Integer, default=0)
    variant_count: Mapped[int] = mapped_column(Integer, default=0)
    changed_field_count: Mapped[int] = mapped_column(Integer, default=0)
    validation_report: Mapped[dict | None] = mapped_column(JSONB)
    is_shopify_ready: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    celery_task_id: Mapped[str | None] = mapped_column(String(64))


class HandleChange(UUIDMixin, TimestampMixin, Base):
    """URL handle change proposals with redirect + rollback bookkeeping."""
    __tablename__ = "handle_changes"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    generated_field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_fields.id", ondelete="SET NULL")
    )
    old_handle: Mapped[str | None] = mapped_column(String(512))
    new_handle: Mapped[str] = mapped_column(String(512))
    collision_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    redirect_requested: Mapped[bool] = mapped_column(Boolean, default=True)
    redirect_created: Mapped[bool] = mapped_column(Boolean, default=False)
    redirect_gid: Mapped[str | None] = mapped_column(String(255))
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default="proposed", index=True)
    # proposed | approved | pushed | failed | rolled_back
