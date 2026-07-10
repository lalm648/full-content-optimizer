"""Generation orchestrator (spec §10, §11, §25).

Responsibilities:
- deterministic idempotency keys so worker retries and provider fallbacks can
  never produce duplicate GeneratedField rows
- ordered fallback chain across providers/models
- guardrail validation with correction-prompt retries
- draft creation with full provenance
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import decrypt_secret
from app.models.ai import AIModel, AIProvider, PromptTemplate
from app.models.enums import FieldStatus, ProviderHealth
from app.models.generation import GeneratedField
from app.models.product import Product
from app.services.ai.adapters import build_adapter
from app.services.ai.base import (
    AIProviderError,
    AIRateLimitError,
    CompletionRequest,
    CompletionResult,
)
from app.services.ai.guardrails import GuardrailResult, validate_output
from app.services.ai.prompts import (
    RenderedPrompt,
    render_correction_prompt,
    render_prompt,
)
from app.services.ai.throttle import ProviderThrottle, in_backoff, record_rate_limit_backoff

logger = get_logger(__name__)

MAX_CORRECTION_RETRIES = 2


class GenerationBlockedError(Exception):
    """Raised when output failed guardrails after all retries → manual review."""
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors[:5]))
        self.errors = errors


def compute_input_hash(product: Product, fields: list[str], options: dict) -> str:
    payload = {
        "title": product.title,
        "body_html": (product.body_html or "")[:5000],
        "facts": product.facts,
        "keywords": product.keywords,
        "fields": sorted(fields),
        "options": {k: options.get(k) for k in
                    ("language", "tone", "market", "instructions", "title_max_chars")},
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def idempotency_key(
    product_id: uuid.UUID,
    field_name: str,
    prompt_version: int | None,
    model_name: str,
    input_hash: str,
    job_id: uuid.UUID | None,
    version_label: int = 1,
) -> str:
    raw = f"{product_id}:{field_name}:{prompt_version or 0}:{model_name}:{input_hash}:{job_id or 'adhoc'}:{version_label}"
    return hashlib.sha256(raw.encode()).hexdigest()


def resolve_model_chain(db: Session, preferred_model_id: uuid.UUID | None) -> list[AIModel]:
    """Preferred model first, then active models by fallback_priority."""
    chain: list[AIModel] = []
    if preferred_model_id:
        preferred = db.get(AIModel, preferred_model_id)
        if preferred and preferred.is_active and preferred.provider.is_active:
            chain.append(preferred)
    fallbacks = db.scalars(
        select(AIModel)
        .join(AIProvider)
        .where(
            AIModel.is_active.is_(True),
            AIProvider.is_active.is_(True),
            AIModel.fallback_priority.isnot(None),
        )
        .order_by(AIModel.fallback_priority)
    ).all()
    for m in fallbacks:
        if all(m.id != c.id for c in chain):
            chain.append(m)
    if not chain:
        default = db.scalars(
            select(AIModel).join(AIProvider).where(
                AIModel.is_default.is_(True), AIModel.is_active.is_(True),
                AIProvider.is_active.is_(True),
            )
        ).first()
        if default:
            chain.append(default)
    return chain


def _call_model(model: AIModel, system: str, user: str, json_mode: bool,
                images: list[str] | None = None) -> CompletionResult:
    provider = model.provider
    api_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else None
    adapter = build_adapter(provider.kind, provider.base_url, api_key)
    request = CompletionRequest(
        system_prompt=system,
        user_prompt=user,
        model=model.name,
        max_tokens=model.max_tokens,
        temperature=model.temperature,
        top_p=model.top_p,
        json_mode=json_mode and model.supports_json_mode,
        timeout_seconds=provider.timeout_seconds,
        images_base64=images or [],
        extra_params=model.extra_params or {},
    )
    throttle = ProviderThrottle(
        str(provider.id), provider.requests_per_minute, provider.concurrent_requests
    )
    with throttle:
        try:
            return adapter.complete(request)
        except AIRateLimitError as exc:
            record_rate_limit_backoff(str(provider.id), exc.retry_after or 30)
            raise


@dataclass
class GenerationOutcome:
    values: dict[str, str]
    guardrails: GuardrailResult
    model: AIModel
    prompt: RenderedPrompt
    completion: CompletionResult
    correction_rounds: int


def generate_for_product(
    db: Session,
    product: Product,
    fields: list[str],
    options: dict,
    model_chain: list[AIModel],
    template: PromptTemplate | None = None,
    taken_handles: set[str] | None = None,
) -> GenerationOutcome:
    """Run the full generate→validate→correct loop over the fallback chain."""
    if not model_chain:
        raise AIProviderError("no active AI models configured", retryable=False,
                              code="no_models")

    # Locked fields are excluded, never overwritten (spec §8)
    locked = set(product.locked_fields or [])
    fields = [f for f in fields if f not in locked]
    if not fields:
        raise GenerationBlockedError(["all requested fields are locked on this product"])

    prompt = render_prompt(db, product, fields, options, template)
    protected = {
        "sku": [v.sku for v in product.variants if v.sku],
        "barcode": [v.barcode for v in product.variants if v.barcode],
    }
    facts = product.facts or {}
    forbidden = options.get("forbidden_words") or []

    last_error: Exception | None = None
    for model in model_chain:
        if in_backoff(str(model.provider_id)):
            continue
        try:
            completion = _call_model(model, prompt.system_prompt, prompt.user_prompt, True)
        except AIProviderError as exc:
            last_error = exc
            logger.warning("ai_model_failed", model=model.name, code=exc.code,
                           retryable=exc.retryable, product_id=str(product.id))
            if not exc.retryable and exc.code == "auth_failed":
                model.provider.health = ProviderHealth.DISCONNECTED
            continue  # fall back to next model

        guard = validate_output(
            completion.text, fields,
            product_facts=facts,
            brand=product.brand or product.vendor,
            protected_values=protected,
            forbidden_words=forbidden,
            taken_handles=taken_handles,
        )
        rounds = 0
        while not guard.ok and rounds < MAX_CORRECTION_RETRIES:
            rounds += 1
            correction = render_correction_prompt(fields, guard.errors, completion.text)
            try:
                completion = _call_model(model, prompt.system_prompt, correction, True)
            except AIProviderError as exc:
                last_error = exc
                break
            guard = validate_output(
                completion.text, fields,
                product_facts=facts,
                brand=product.brand or product.vendor,
                protected_values=protected,
                forbidden_words=forbidden,
                taken_handles=taken_handles,
            )
        if guard.ok:
            return GenerationOutcome(
                values=guard.values, guardrails=guard, model=model,
                prompt=prompt, completion=completion, correction_rounds=rounds,
            )
        # guardrails still failing on this model → try next model in the chain
        last_error = GenerationBlockedError(guard.errors)
        logger.warning("guardrails_rejected", model=model.name,
                       product_id=str(product.id), errors=guard.errors[:5])

    if isinstance(last_error, GenerationBlockedError):
        raise last_error
    raise last_error or AIProviderError("all models in the chain failed")


def persist_drafts(
    db: Session,
    product: Product,
    outcome: GenerationOutcome,
    job_id: uuid.UUID | None,
    job_item_id: uuid.UUID | None,
    input_hash: str,
    template: PromptTemplate | None,
    options: dict,
    version_label: int = 1,
) -> list[GeneratedField]:
    """Insert GeneratedField drafts, skipping any idempotency-key duplicates
    (a retried task or a fallback re-run finds the existing rows and stops)."""
    created: list[GeneratedField] = []
    original_map = {
        "title": product.title,
        "description": product.body_html,
        "seo_title": product.seo_title,
        "meta_description": product.seo_description,
        "handle": product.handle,
        "tags": json.dumps(product.tags or [], ensure_ascii=False),
        "product_type": product.product_type,
        "category": product.category,
        "image_alt_text": product.images[0].alt_text if product.images else None,
    }
    prompt_version = outcome.prompt.template_version

    for field_name, value in outcome.values.items():
        key = idempotency_key(
            product.id, field_name, prompt_version, outcome.model.name,
            input_hash, job_id, version_label,
        )
        exists = db.scalars(
            select(GeneratedField).where(GeneratedField.idempotency_key == key)
        ).first()
        if exists:
            created.append(exists)
            continue
        gf = GeneratedField(
            product_id=product.id,
            job_id=job_id,
            job_item_id=job_item_id,
            field_name=field_name,
            version_label=version_label,
            original_value=original_map.get(field_name),
            generated_value=value,
            status=FieldStatus.NEEDS_REVIEW,
            idempotency_key=key,
            prompt_template_id=template.id if template else None,
            prompt_version=prompt_version,
            provider_id=outcome.model.provider_id,
            model_name=outcome.model.name,
            model_params={
                "max_tokens": outcome.model.max_tokens,
                "temperature": outcome.model.temperature,
                "top_p": outcome.model.top_p,
            },
            input_data={"options": {k: options.get(k) for k in
                                    ("language", "tone", "market", "instructions")},
                        "guidelines": outcome.prompt.guidelines_applied,
                        "input_hash": input_hash},
            raw_output=outcome.completion.text[:50_000],
            tokens_used=outcome.completion.total_tokens,
            validation={"warnings": outcome.guardrails.warnings,
                        "correction_rounds": outcome.correction_rounds},
            confidence=max(0.2, 1.0 - 0.25 * outcome.correction_rounds
                           - 0.05 * len(outcome.guardrails.warnings)),
        )
        db.add(gf)
        created.append(gf)
    db.flush()
    return created
