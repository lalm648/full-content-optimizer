import uuid
from datetime import datetime

from sqlalchemy import (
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
from app.models.enums import FieldStatus, JobItemStatus, JobStatus


class GenerationJob(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "generation_jobs"

    batch_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), index=True
    )
    job_type: Mapped[str] = mapped_column(String(30), default="generation")  # generation | audit | image_analysis
    fields: Mapped[list] = mapped_column(JSONB)          # GenerationField values requested
    options: Mapped[dict] = mapped_column(JSONB, default=dict)  # language, tone, market, versions, filters…
    prompt_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="SET NULL")
    )
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    ai_model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_models.id", ondelete="SET NULL")
    )

    status: Mapped[str] = mapped_column(String(30), default=JobStatus.PENDING, index=True)
    product_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    estimated_requests: Mapped[int] = mapped_column(Integer, default=0)
    estimated_tokens: Mapped[int] = mapped_column(Integer, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_name: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["GenerationJobItem"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="noload"
    )

    @property
    def pending_count(self) -> int:
        return max(
            0, self.product_count - self.completed_count - self.failed_count - self.skipped_count
        )


class GenerationJobItem(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "generation_job_items"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generation_jobs.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), default=JobItemStatus.PENDING, index=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(60))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    celery_task_id: Mapped[str | None] = mapped_column(String(64))

    job: Mapped[GenerationJob] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("job_id", "product_id", name="uq_job_item_product"),
    )


class GeneratedField(UUIDMixin, TimestampMixin, Base):
    """One AI-generated draft value for one product field. Never applied live
    until approved; the products table is only touched on approval."""
    __tablename__ = "generated_fields"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    image_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("product_images.id", ondelete="CASCADE")
    )  # set for image_alt_text drafts
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generation_jobs.id", ondelete="SET NULL"), index=True
    )
    job_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generation_job_items.id", ondelete="SET NULL")
    )
    field_name: Mapped[str] = mapped_column(String(50), index=True)
    version_label: Mapped[int] = mapped_column(Integer, default=1)  # multi-version generation

    original_value: Mapped[str | None] = mapped_column(Text)
    generated_value: Mapped[str | None] = mapped_column(Text)
    edited_value: Mapped[str | None] = mapped_column(Text)  # manual edits before approval

    status: Mapped[str] = mapped_column(
        String(40), default=FieldStatus.GENERATED_DRAFT, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)

    # Full provenance (spec §14)
    prompt_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="SET NULL")
    )
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_providers.id", ondelete="SET NULL")
    )
    model_name: Mapped[str | None] = mapped_column(String(255))
    model_params: Mapped[dict | None] = mapped_column(JSONB)
    input_data: Mapped[dict | None] = mapped_column(JSONB)
    raw_output: Mapped[str | None] = mapped_column(Text)
    tokens_used: Mapped[int | None] = mapped_column(Integer)

    validation: Mapped[dict | None] = mapped_column(JSONB)  # warnings, scores before/after
    confidence: Mapped[float | None] = mapped_column(Float)

    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    regenerate_instructions: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_generated_fields_product_field", "product_id", "field_name"),
        Index("ix_generated_fields_status_field", "status", "field_name"),
    )

    @property
    def effective_value(self) -> str | None:
        return self.edited_value if self.edited_value is not None else self.generated_value


class QueueEvent(UUIDMixin, Base):
    """Job lifecycle log: queued/started/retried/failed/completed/paused/…"""
    __tablename__ = "queue_events"

    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generation_jobs.id", ondelete="CASCADE"), index=True
    )
    job_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generation_job_items.id", ondelete="CASCADE")
    )
    queue_name: Mapped[str | None] = mapped_column(String(60), index=True)
    event: Mapped[str] = mapped_column(String(40), index=True)
    detail: Mapped[dict | None] = mapped_column(JSONB)
    worker_name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )


class ApprovalRecord(UUIDMixin, Base):
    """Immutable record of every approve/reject/regenerate decision."""
    __tablename__ = "approval_records"

    generated_field_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_fields.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(40))  # approved | rejected | regeneration_requested | edited | restored
    field_name: Mapped[str] = mapped_column(String(50))
    previous_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
