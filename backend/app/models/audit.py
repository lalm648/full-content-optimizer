import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDMixin, utcnow


class ContentAudit(UUIDMixin, Base):
    """One audit run result for one product (history kept)."""
    __tablename__ = "content_audits"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    overall_score: Mapped[float] = mapped_column(Float)
    seo_score: Mapped[float] = mapped_column(Float)
    completeness_score: Mapped[float] = mapped_column(Float)
    uniqueness_score: Mapped[float] = mapped_column(Float)
    readability_score: Mapped[float] = mapped_column(Float)
    conversion_score: Mapped[float] = mapped_column(Float)
    technical_score: Mapped[float] = mapped_column(Float)
    image_score: Mapped[float] = mapped_column(Float)
    issue_count: Mapped[int] = mapped_column(Integer, default=0)
    critical_count: Mapped[int] = mapped_column(Integer, default=0)
    high_count: Mapped[int] = mapped_column(Integer, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, default=0)
    low_count: Mapped[int] = mapped_column(Integer, default=0)
    engine_version: Mapped[str] = mapped_column(String(20), default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )

    issues: Mapped[list["AuditIssue"]] = relationship(
        back_populates="audit", cascade="all, delete-orphan", lazy="selectin"
    )


class AuditIssue(UUIDMixin, Base):
    __tablename__ = "audit_issues"

    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_audits.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(80), index=True)   # e.g. missing_description
    severity: Mapped[str] = mapped_column(String(20), index=True)
    field_name: Mapped[str | None] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict | None] = mapped_column(JSONB)
    is_resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    audit: Mapped[ContentAudit] = relationship(back_populates="issues")

    __table_args__ = (
        Index("ix_audit_issues_code_severity", "code", "severity"),
    )
