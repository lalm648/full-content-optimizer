"""AI provider & model administration. API keys encrypted; never echoed."""
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, require_permission
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.models.ai import AIModel, AIProvider
from app.models.enums import ProviderKind
from app.services.activity import log_activity
from app.services.ai.adapters import build_adapter

router = APIRouter(prefix="/api/models", tags=["ai-models"])


def _provider_row(p: AIProvider) -> dict:
    return {
        "id": str(p.id),
        "name": p.name,
        "kind": p.kind,
        "base_url": p.base_url,
        "api_key_preview": mask_secret(decrypt_secret(p.api_key_encrypted))
        if p.api_key_encrypted else None,
        "is_active": p.is_active,
        "requests_per_minute": p.requests_per_minute,
        "concurrent_requests": p.concurrent_requests,
        "timeout_seconds": p.timeout_seconds,
        "retry_count": p.retry_count,
        "health": p.health,
        "health_detail": p.health_detail,
        "last_health_check": p.last_health_check.isoformat() if p.last_health_check else None,
        "avg_latency_ms": p.avg_latency_ms,
        "models": [_model_row(m) for m in p.models],
    }


def _model_row(m: AIModel) -> dict:
    return {
        "id": str(m.id),
        "provider_id": str(m.provider_id),
        "name": m.name,
        "display_name": m.display_name or m.name,
        "max_tokens": m.max_tokens,
        "temperature": m.temperature,
        "top_p": m.top_p,
        "supports_json_mode": m.supports_json_mode,
        "supports_vision": m.supports_vision,
        "cost_per_1k_input_tokens": m.cost_per_1k_input_tokens,
        "cost_per_1k_output_tokens": m.cost_per_1k_output_tokens,
        "default_language": m.default_language,
        "is_default": m.is_default,
        "is_active": m.is_active,
        "fallback_priority": m.fallback_priority,
    }


@router.get("/providers", dependencies=[require_permission("products.read")])
async def list_providers(db: DB):
    providers = (await db.scalars(
        select(AIProvider).order_by(AIProvider.created_at))).all()
    return [_provider_row(p) for p in providers]


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    kind: ProviderKind
    base_url: str | None = None
    api_key: str | None = None
    requests_per_minute: int = Field(default=60, ge=1, le=100_000)
    concurrent_requests: int = Field(default=4, ge=1, le=256)
    timeout_seconds: int = Field(default=120, ge=5, le=900)
    retry_count: int = Field(default=3, ge=0, le=10)


@router.post("/providers", status_code=201, dependencies=[require_permission("models.manage")])
async def create_provider(body: ProviderCreate, db: DB, user: CurrentUser):
    provider = AIProvider(
        name=body.name, kind=body.kind, base_url=body.base_url,
        api_key_encrypted=encrypt_secret(body.api_key) if body.api_key else None,
        requests_per_minute=body.requests_per_minute,
        concurrent_requests=body.concurrent_requests,
        timeout_seconds=body.timeout_seconds,
        retry_count=body.retry_count,
    )
    db.add(provider)
    await db.flush()
    await log_activity(db, "ai_provider_created", user_id=user.id,
                       user_email=user.email, entity_type="ai_provider",
                       entity_id=provider.id, new_value=body.name)
    await db.commit()
    return _provider_row(provider)


class ProviderUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    is_active: bool | None = None
    requests_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    concurrent_requests: int | None = Field(default=None, ge=1, le=256)
    timeout_seconds: int | None = Field(default=None, ge=5, le=900)
    retry_count: int | None = Field(default=None, ge=0, le=10)


@router.patch("/providers/{provider_id}", dependencies=[require_permission("models.manage")])
async def update_provider(provider_id: uuid.UUID, body: ProviderUpdate,
                          db: DB, user: CurrentUser):
    provider = await db.get(AIProvider, provider_id)
    if provider is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Provider not found")
    data = body.model_dump(exclude_none=True)
    if "api_key" in data:
        provider.api_key_encrypted = encrypt_secret(data.pop("api_key"))
    for key, value in data.items():
        setattr(provider, key, value)
    await log_activity(db, "ai_provider_updated", user_id=user.id,
                       user_email=user.email, entity_type="ai_provider",
                       entity_id=provider.id, detail={"fields": list(data)})
    await db.commit()
    return _provider_row(provider)


@router.post("/providers/{provider_id}/test", dependencies=[require_permission("models.manage")])
async def test_provider(provider_id: uuid.UUID, db: DB):
    provider = await db.get(AIProvider, provider_id)
    if provider is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Provider not found")
    api_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else None
    import anyio
    adapter = build_adapter(provider.kind, provider.base_url, api_key)
    healthy, detail = await anyio.to_thread.run_sync(adapter.health_check)
    provider.health = "connected" if healthy else "unavailable"
    provider.health_detail = detail
    await db.commit()
    return {"ok": healthy, "detail": detail}


class ModelCreate(BaseModel):
    provider_id: uuid.UUID
    name: str = Field(min_length=1, max_length=255)
    display_name: str = ""
    max_tokens: int = Field(default=2048, ge=64, le=128_000)
    temperature: float = Field(default=0.7, ge=0, le=2)
    top_p: float = Field(default=0.9, ge=0, le=1)
    supports_json_mode: bool = False
    supports_vision: bool = False
    cost_per_1k_input_tokens: float = 0.0
    cost_per_1k_output_tokens: float = 0.0
    default_language: str = "en"
    is_default: bool = False
    fallback_priority: int | None = None


@router.post("", status_code=201, dependencies=[require_permission("models.manage")])
async def create_model(body: ModelCreate, db: DB, user: CurrentUser):
    provider = await db.get(AIProvider, body.provider_id)
    if provider is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provider not found")
    if body.is_default:
        for m in (await db.scalars(select(AIModel).where(AIModel.is_default))).all():
            m.is_default = False
    model = AIModel(**body.model_dump())
    db.add(model)
    await db.flush()
    await log_activity(db, "ai_model_created", user_id=user.id,
                       user_email=user.email, entity_type="ai_model",
                       entity_id=model.id, new_value=body.name)
    await db.commit()
    return _model_row(model)


class ModelUpdate(BaseModel):
    display_name: str | None = None
    max_tokens: int | None = Field(default=None, ge=64, le=128_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    supports_json_mode: bool | None = None
    supports_vision: bool | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    fallback_priority: int | None = None
    cost_per_1k_input_tokens: float | None = None
    cost_per_1k_output_tokens: float | None = None


@router.patch("/{model_id}", dependencies=[require_permission("models.manage")])
async def update_model(model_id: uuid.UUID, body: ModelUpdate, db: DB, user: CurrentUser):
    model = await db.get(AIModel, model_id)
    if model is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model not found")
    data = body.model_dump(exclude_none=True)
    if data.get("is_default"):
        for m in (await db.scalars(select(AIModel).where(AIModel.is_default))).all():
            m.is_default = False
    for key, value in data.items():
        setattr(model, key, value)
    await log_activity(db, "ai_model_updated", user_id=user.id, user_email=user.email,
                       entity_type="ai_model", entity_id=model.id,
                       detail={"fields": list(data)})
    await db.commit()
    return _model_row(model)


@router.get("", dependencies=[require_permission("products.read")])
async def list_models(db: DB):
    models = (await db.scalars(
        select(AIModel).order_by(AIModel.fallback_priority.nullslast(),
                                 AIModel.created_at))).all()
    return [_model_row(m) for m in models]
