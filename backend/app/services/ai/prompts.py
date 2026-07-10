"""Prompt template rendering + brand-guideline merging (spec §13–14)."""
from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai import BrandGuideline, PromptTemplate, PromptVersion
from app.models.product import Product
from app.services.audit_engine import strip_html

FIELD_INSTRUCTIONS: dict[str, str] = {
    "title": "An optimized product title. Clear product identity: brand, product type, key attribute. No promotional filler, no ALL CAPS. Maximum {title_max} characters.",
    "description": "A long HTML product description using only <p>, <ul>, <li>, <strong>, <em>, <h2>, <h3>, <br> tags. Structure: engaging introduction, key features as a bulleted list, benefits, use cases. Write for real customers. Never invent specifications.",
    "bullet_points": "An array of 4-6 short selling-point strings, each stating one concrete feature or benefit.",
    "usp": "One sentence stating the strongest unique selling proposition, based only on provided facts.",
    "seo_title": "An SEO page title between 50 and 60 characters including the most important keyword naturally.",
    "meta_description": "A meta description between 120 and 160 characters with a clear value proposition and a natural call to action.",
    "handle": "A URL handle: lowercase words separated by hyphens, no stop words, keep brand and model numbers, maximum 70 characters.",
    "image_alt_text": "Concise, image-specific ALT text describing what is visible. No keyword stuffing.",
    "tags": "An array of 5-12 relevant tag strings (product type, attributes, use cases, audience).",
    "product_type": "The single most accurate product type name.",
    "category": "The most appropriate product category path.",
    "metafields": "An object of suggested structured attributes actually supported by the provided facts (e.g. color, material, fit). Omit anything unknown.",
    "search_synonyms": "An array of internal search synonym strings customers might type.",
}

DEFAULT_SYSTEM_PROMPT = """You are a senior e-commerce content specialist writing product content for an online store.

Hard rules — violating any of these makes the output unusable:
1. Respond with ONLY a valid JSON object. No markdown fences, no commentary.
2. Include exactly the requested keys, no others.
3. NEVER invent technical specifications, materials, dimensions, certifications, awards, or warranty claims. Use only the provided product facts. If something is unknown, omit it.
4. Never change, mention, or generate SKUs, barcodes, prices, or inventory data.
5. Do not contradict the provided product facts.
6. No keyword stuffing, no repetitive sentence openings, no generic filler like "high quality product".
7. Write in {language} for the {market} market. Tone: {tone}.
{guideline_block}"""

DEFAULT_USER_PROMPT = """Generate the following fields for this product: {fields_list}

Field requirements:
{field_instructions}

Product data:
{product_json}

{keywords_block}{instructions_block}Respond with a single JSON object with exactly these keys: {fields_list}."""

CORRECTION_PROMPT = """Your previous output failed validation:
{validation_errors}

Previous output:
{previous_output}

Produce a corrected JSON object with exactly these keys: {fields_list}. Fix every listed problem. Respond with ONLY the JSON object."""


@dataclass
class RenderedPrompt:
    system_prompt: str
    user_prompt: str
    template_id: str | None
    template_version: int | None
    guidelines_applied: list[str]


def product_snapshot_for_prompt(product: Product, max_desc_chars: int = 4000) -> dict:
    """The facts the model is allowed to use. Deliberately excludes price,
    inventory, and barcodes so they can never leak into generated copy."""
    return {
        "title": product.title,
        "brand": product.brand or product.vendor,
        "vendor": product.vendor,
        "product_type": product.product_type,
        "category": product.category,
        "tags": product.tags or [],
        "current_description_text": strip_html(product.body_html)[:max_desc_chars] or None,
        "current_seo_title": product.seo_title,
        "current_meta_description": product.seo_description,
        "current_handle": product.handle,
        "facts": product.facts or {},
        "keywords": product.keywords or [],
        "options": product.options or [],
        "variant_options": [
            {"option1": v.option1, "option2": v.option2, "option3": v.option3}
            for v in (product.variants or [])[:20]
        ],
        "image_count": len(product.images or []),
        "image_alt_texts": [img.alt_text for img in (product.images or [])[:10]],
    }


def resolve_guidelines(db: Session, product: Product) -> tuple[str, list[str]]:
    """Merge matching brand guidelines, most specific last (so it wins)."""
    rows = db.scalars(
        select(BrandGuideline).where(BrandGuideline.is_active.is_(True))
    ).all()

    def specificity(g: BrandGuideline) -> int:
        score = 0
        for attr, value in (
            ("store_id", product.store_id),
            ("brand", product.brand),
            ("vendor", product.vendor),
            ("category", product.category),
            ("product_type", product.product_type),
        ):
            gval = getattr(g, attr)
            if gval is None:
                continue
            if value is None or str(gval).lower() != str(value).lower():
                return -1  # scoped to something else — not applicable
            score += 1
        return score

    applicable = sorted(
        (g for g in rows if specificity(g) >= 0),
        key=lambda g: (specificity(g), g.priority),
    )
    merged: dict = {}
    names: list[str] = []
    for g in applicable:
        merged.update(g.rules or {})
        names.append(g.name)
    if not merged:
        return "", names

    lines = ["Brand guidelines (mandatory):"]
    if merged.get("tone"):
        lines.append(f"- Tone of voice: {merged['tone']}")
    if merged.get("forbidden_words"):
        lines.append(f"- NEVER use these words: {', '.join(merged['forbidden_words'])}")
    if merged.get("required_words"):
        lines.append(f"- Must naturally include: {', '.join(merged['required_words'])}")
    if merged.get("terminology"):
        pairs = "; ".join(f"say '{v}' not '{k}'" for k, v in merged["terminology"].items())
        lines.append(f"- Terminology: {pairs}")
    if merged.get("title_structure"):
        lines.append(f"- Title structure: {merged['title_structure']}")
    if merged.get("description_structure"):
        lines.append(f"- Description structure: {merged['description_structure']}")
    if merged.get("bullet_format"):
        lines.append(f"- Bullet format: {merged['bullet_format']}")
    if merged.get("cta_format"):
        lines.append(f"- Call-to-action style: {merged['cta_format']}")
    if merged.get("capitalization"):
        lines.append(f"- Capitalization: {merged['capitalization']}")
    if merged.get("measurement_system"):
        lines.append(f"- Measurement system: {merged['measurement_system']}")
    if merged.get("custom_requirements"):
        lines.append(f"- Additional requirements: {merged['custom_requirements']}")
    return "\n".join(lines), names


def render_prompt(
    db: Session,
    product: Product,
    fields: list[str],
    options: dict,
    template: PromptTemplate | None = None,
) -> RenderedPrompt:
    language = options.get("language", "en")
    market = options.get("market", "US")
    tone = options.get("tone", "professional and helpful")
    title_max = int(options.get("title_max_chars", 80))

    guideline_block, applied = resolve_guidelines(db, product)
    if options.get("tone"):
        tone = options["tone"]

    version: PromptVersion | None = None
    if template:
        version = next(
            (v for v in template.versions if v.version == template.current_version),
            template.versions[0] if template.versions else None,
        )

    system_tpl = version.system_prompt if version else DEFAULT_SYSTEM_PROMPT
    user_tpl = version.user_prompt if version else DEFAULT_USER_PROMPT

    field_instructions = "\n".join(
        f"- {f}: {FIELD_INSTRUCTIONS.get(f, 'Appropriate content for this field.')}".replace(
            "{title_max}", str(title_max)
        )
        for f in fields
    )
    keywords = options.get("keywords") or product.keywords or []
    keywords_block = (
        f"Target keywords (use naturally, never stuff): {', '.join(keywords)}\n\n"
        if keywords else ""
    )
    instructions_block = (
        f"Additional instructions: {options['instructions']}\n\n"
        if options.get("instructions") else ""
    )

    context = {
        "language": language,
        "market": market,
        "tone": tone,
        "guideline_block": guideline_block,
        "fields_list": ", ".join(fields),
        "field_instructions": field_instructions,
        "product_json": json.dumps(
            product_snapshot_for_prompt(product), ensure_ascii=False, indent=2
        ),
        "keywords_block": keywords_block,
        "instructions_block": instructions_block,
    }

    def safe_format(tpl: str) -> str:
        out = tpl
        for key, value in context.items():
            out = out.replace("{" + key + "}", str(value))
        return out

    return RenderedPrompt(
        system_prompt=safe_format(system_tpl),
        user_prompt=safe_format(user_tpl),
        template_id=str(template.id) if template else None,
        template_version=version.version if version else None,
        guidelines_applied=applied,
    )


def render_correction_prompt(fields: list[str], errors: list[str], previous: str) -> str:
    return (
        CORRECTION_PROMPT
        .replace("{validation_errors}", "\n".join(f"- {e}" for e in errors))
        .replace("{previous_output}", previous[:6000])
        .replace("{fields_list}", ", ".join(fields))
    )


def estimate_tokens_for_product(product: Product, fields: list[str]) -> int:
    """Rough pre-job estimate: prompt chars / 4 + expected output per field."""
    snapshot_chars = len(json.dumps(product_snapshot_for_prompt(product), ensure_ascii=False))
    prompt_tokens = (snapshot_chars + 1500) // 4
    output_tokens = sum(
        {"description": 700, "bullet_points": 150, "metafields": 120}.get(f, 60)
        for f in fields
    )
    return prompt_tokens + output_tokens
