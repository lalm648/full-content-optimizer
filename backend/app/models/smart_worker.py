import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin
from app.models.enums import SmartWorkerMode


class SmartWorkerRule(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "smart_worker_rules"

    name: Mapped[str] = mapped_column(String(255))
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(20), default=SmartWorkerMode.AUDIT_ONLY)
    schedule: Mapped[str] = mapped_column(String(20), default="daily")  # hourly|daily|weekly|manual
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # What to look for
    checks: Mapped[list] = mapped_column(JSONB, default=list)
    # e.g. ["missing_description","missing_seo","missing_alt_text","weak_title",
    #       "duplicate_content","low_score","weak_handle","stale_products",…]
    min_score_threshold: Mapped[float | None] = mapped_column(Float)
    stale_days: Mapped[int | None] = mapped_column(Integer)
    max_drafts_per_run: Mapped[int] = mapped_column(Integer, default=200)
    fields_to_generate: Mapped[list] = mapped_column(JSONB, default=list)
    ai_model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_models.id", ondelete="SET NULL")
    )
    # Guardrail: auto-publish must be deliberately enabled by an admin AND scoped
    auto_publish_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_publish_fields: Mapped[list | None] = mapped_column(JSONB)
    notify_user_ids: Mapped[list | None] = mapped_column(JSONB)

    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SmartWorkerRun(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "smart_worker_runs"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("smart_worker_rules.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="running", index=True)
    # running | completed | failed
    products_scanned: Mapped[int] = mapped_column(Integer, default=0)
    issues_found: Mapped[int] = mapped_column(Integer, default=0)
    drafts_generated: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list | None] = mapped_column(JSONB)
    findings: Mapped[dict | None] = mapped_column(JSONB)  # per-check counts
    generation_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generation_jobs.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
