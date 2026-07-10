import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDMixin
from app.models.enums import ProviderHealth


class AIProvider(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "ai_providers"

    name: Mapped[str] = mapped_column(String(255), unique=True)
    kind: Mapped[str] = mapped_column(String(40))  # ProviderKind
    base_url: Mapped[str | None] = mapped_column(String(1024))
    api_key_encrypted: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    requests_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    concurrent_requests: Mapped[int] = mapped_column(Integer, default=4)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=120)
    retry_count: Mapped[int] = mapped_column(Integer, default=3)

    health: Mapped[str] = mapped_column(String(30), default=ProviderHealth.UNKNOWN)
    last_health_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    health_detail: Mapped[str | None] = mapped_column(Text)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float)

    models: Mapped[list["AIModel"]] = relationship(
        back_populates="provider", cascade="all, delete-orphan", lazy="selectin"
    )


class AIModel(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "ai_models"

    provider_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_providers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))          # model identifier sent to API
    display_name: Mapped[str] = mapped_column(String(255), default="")
    max_tokens: Mapped[int] = mapped_column(Integer, default=2048)
    temperature: Mapped[float] = mapped_column(Float, default=0.7)
    top_p: Mapped[float] = mapped_column(Float, default=0.9)
    supports_json_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_vision: Mapped[bool] = mapped_column(Boolean, default=False)
    cost_per_1k_input_tokens: Mapped[float] = mapped_column(Float, default=0.0)
    cost_per_1k_output_tokens: Mapped[float] = mapped_column(Float, default=0.0)
    default_language: Mapped[str] = mapped_column(String(10), default="en")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    fallback_priority: Mapped[int | None] = mapped_column(Integer)  # ordered fallback chain
    extra_params: Mapped[dict | None] = mapped_column(JSONB)

    provider: Mapped[AIProvider] = relationship(back_populates="models")

    __table_args__ = (
        UniqueConstraint("provider_id", "name", name="uq_ai_model_provider_name"),
    )


class PromptTemplate(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "prompt_templates"

    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    field_name: Mapped[str | None] = mapped_column(String(50), index=True)  # None = multi-field
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1)

    versions: Mapped[list["PromptVersion"]] = relationship(
        back_populates="template", cascade="all, delete-orphan", lazy="selectin",
        order_by="PromptVersion.version.desc()",
    )


class PromptVersion(UUIDMixin, TimestampMixin, Base):
    """Immutable prompt snapshots — every generated record references one."""
    __tablename__ = "prompt_versions"

    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    system_prompt: Mapped[str] = mapped_column(Text)
    user_prompt: Mapped[str] = mapped_column(Text)   # supports {placeholders}
    output_schema: Mapped[dict | None] = mapped_column(JSONB)  # expected JSON schema
    change_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    template: Mapped[PromptTemplate] = relationship(back_populates="versions")

    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_prompt_version"),
    )


class BrandGuideline(UUIDMixin, TimestampMixin, Base):
    """Scoped rule sets merged most-specific-last at generation time."""
    __tablename__ = "brand_guidelines"

    name: Mapped[str] = mapped_column(String(255))
    # Scope — any combination; all-null = global default
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    brand: Mapped[str | None] = mapped_column(String(255), index=True)
    vendor: Mapped[str | None] = mapped_column(String(255))
    category: Mapped[str | None] = mapped_column(String(255))
    product_type: Mapped[str | None] = mapped_column(String(255))
    collection: Mapped[str | None] = mapped_column(String(255))
    country: Mapped[str | None] = mapped_column(String(10))
    language: Mapped[str | None] = mapped_column(String(10))

    rules: Mapped[dict] = mapped_column(JSONB, default=dict)
    # tone, terminology{}, forbidden_words[], required_words[], title_structure,
    # description_structure, bullet_format, cta_format, seo_limits{}, capitalization,
    # measurement_system, currency, gender_terms{}, custom_requirements
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)  # tie-break within same scope depth
