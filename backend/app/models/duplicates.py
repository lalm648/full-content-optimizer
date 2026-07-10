import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDMixin, utcnow
from app.models.enums import DuplicateResolution


class DuplicateGroup(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "duplicate_groups"

    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(40), index=True)   # DuplicateKind
    similarity_score: Mapped[float] = mapped_column(Float)
    evidence: Mapped[dict] = mapped_column(JSONB)  # matching fields, diff fields, per-signal scores
    recommended_master_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL")
    )
    resolution: Mapped[str] = mapped_column(
        String(40), default=DuplicateResolution.UNRESOLVED, index=True
    )
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["DuplicateGroupItem"]] = relationship(
        back_populates="group", cascade="all, delete-orphan", lazy="selectin"
    )
    merge_suggestion: Mapped["MergeSuggestion | None"] = relationship(
        back_populates="group", uselist=False, lazy="selectin"
    )


class DuplicateGroupItem(UUIDMixin, Base):
    __tablename__ = "duplicate_group_items"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("duplicate_groups.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    is_master: Mapped[bool] = mapped_column(Boolean, default=False)

    group: Mapped[DuplicateGroup] = relationship(back_populates="items")


class MergeSuggestion(UUIDMixin, TimestampMixin, Base):
    """A reviewable merge plan. Never executed automatically; rollback data kept."""
    __tablename__ = "merge_suggestions"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("duplicate_groups.id", ondelete="CASCADE"), unique=True
    )
    master_product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL")
    )
    plan: Mapped[dict] = mapped_column(JSONB)       # field-by-field merged content + variant moves
    rollback_data: Mapped[dict | None] = mapped_column(JSONB)  # pre-merge snapshots
    status: Mapped[str] = mapped_column(String(30), default="proposed", index=True)
    # proposed | approved | applied | rolled_back | rejected
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    group: Mapped[DuplicateGroup] = relationship(back_populates="merge_suggestion")
