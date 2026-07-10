"""Product image intelligence (spec §12) using vision-capable models.

Downloads the image, sends it to the first vision-capable model in the chain,
and stores a structured analysis on the ProductImage row. ALT text generation
consumes this analysis so it only claims what was actually seen.
"""
from __future__ import annotations

import base64
import json

import httpx
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.ai import AIModel
from app.models.product import ProductImage
from app.services.ai.base import AIProviderError
from app.services.ai.generate import _call_model
from app.services.ai.guardrails import parse_model_json

logger = get_logger(__name__)

MAX_IMAGE_BYTES = 8 * 1024 * 1024

VISION_SYSTEM_PROMPT = """You are a product photography analyst. Look at the image and report ONLY what you can clearly see. Respond with ONLY a JSON object:
{
  "product_type": string or null,
  "colors": [strings],
  "pattern": string or null,
  "material_guess": string or null,
  "material_confidence": "high" | "low" | null,
  "view": "front" | "back" | "side" | "detail" | "packaging" | "lifestyle" | "model" | "product_only",
  "has_visible_branding": boolean,
  "branding_text": string or null,
  "orientation": "upright" | "flat" | "angled" | null,
  "description": one factual sentence describing what is visible
}
Never guess brands, materials, or features you cannot clearly see. Use null when unsure."""


def fetch_image_base64(src: str, timeout: int = 30) -> str:
    response = httpx.get(src, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    if len(response.content) > MAX_IMAGE_BYTES:
        raise ValueError(f"image exceeds {MAX_IMAGE_BYTES} bytes")
    return base64.b64encode(response.content).decode()


def analyze_image(db: Session, image: ProductImage, model_chain: list[AIModel]) -> dict:
    vision_models = [m for m in model_chain if m.supports_vision]
    if not vision_models:
        raise AIProviderError("no vision-capable AI model configured", retryable=False,
                              code="no_vision_model")
    img_b64 = fetch_image_base64(image.src)

    last_error: Exception | None = None
    for model in vision_models:
        try:
            completion = _call_model(
                model, VISION_SYSTEM_PROMPT,
                "Analyze this product image.", json_mode=True, images=[img_b64],
            )
            analysis = parse_model_json(completion.text)
            image.analysis = analysis
            image.analysis_status = "completed"
            db.flush()
            return analysis
        except (AIProviderError, ValueError) as exc:
            last_error = exc
            logger.warning("image_analysis_failed", model=model.name, error=str(exc))
    image.analysis_status = "failed"
    db.flush()
    raise last_error or AIProviderError("image analysis failed")


def alt_text_from_analysis(analysis: dict, product_title: str | None) -> str:
    """Deterministic, non-hallucinating ALT text from confirmed visual facts."""
    parts: list[str] = []
    colors = analysis.get("colors") or []
    if colors:
        parts.append(" and ".join(colors[:2]))
    ptype = analysis.get("product_type") or (product_title or "product")
    parts.append(str(ptype))
    view = analysis.get("view")
    view_phrases = {
        "front": "front view", "back": "back view", "side": "side view",
        "detail": "close-up detail", "packaging": "with packaging",
        "lifestyle": "in a lifestyle setting", "model": "worn by a model",
    }
    if view in view_phrases:
        parts.append(f"— {view_phrases[view]}")
    pattern = analysis.get("pattern")
    if pattern and str(pattern).lower() not in ("plain", "solid", "none"):
        parts.insert(1, f"{pattern}")
    alt = " ".join(str(p) for p in parts).strip()
    return alt[:1].upper() + alt[1:200]
