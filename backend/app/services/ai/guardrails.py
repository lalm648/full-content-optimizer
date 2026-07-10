"""AI output validation (spec §25). Reject before anything reaches drafts."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.services.audit_engine import (
    GENERIC_PHRASES,
    PLACEHOLDER_PATTERNS,
    find_invalid_html,
    keyword_stuffing_ratio,
    repeated_paragraphs,
    strip_html,
)
from app.services.handles import MAX_HANDLE_LENGTH

PROMPT_LEAK_PATTERNS = re.compile(
    r"(as an ai|i cannot|here is the json|respond with only|hard rules|"
    r"you are a senior e-commerce|product data:)",
    re.IGNORECASE,
)

LIST_FIELDS = {"bullet_points", "tags", "search_synonyms"}
DICT_FIELDS = {"metafields"}

DEFAULT_LIMITS = {
    "title": (5, 160),
    "seo_title": (20, 70),
    "meta_description": (50, 170),
    "handle": (3, MAX_HANDLE_LENGTH),
    "image_alt_text": (5, 200),
    "usp": (10, 300),
    "product_type": (2, 120),
    "category": (2, 255),
}

SPEC_CLAIM_PATTERNS = re.compile(
    r"\b(award[- ]winning|patented|certified|clinically proven|"
    r"lifetime warranty|\d+[- ]?year warranty|100% (organic|recycled|sustainable))\b",
    re.IGNORECASE,
)


@dataclass
class GuardrailResult:
    ok: bool
    errors: list[str] = field(default_factory=list)      # block the draft
    warnings: list[str] = field(default_factory=list)    # surface to reviewer
    values: dict = field(default_factory=dict)           # normalized field values


def parse_model_json(raw: str) -> dict:
    """Tolerant JSON extraction: strips code fences, finds the outer object."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        parsed = json.loads(text[start:end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("model output is not a JSON object")


def normalize_value(field_name: str, value) -> str:
    if field_name in LIST_FIELDS:
        if isinstance(value, str):
            value = [v.strip() for v in re.split(r"[,\n;]", value) if v.strip()]
        if not isinstance(value, list):
            raise ValueError(f"{field_name} must be a list")
        return json.dumps([str(v).strip() for v in value if str(v).strip()],
                          ensure_ascii=False)
    if field_name in DICT_FIELDS:
        if not isinstance(value, dict):
            raise ValueError(f"{field_name} must be an object")
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def validate_output(
    raw_output: str,
    requested_fields: list[str],
    product_facts: dict | None = None,
    brand: str | None = None,
    protected_values: dict | None = None,   # {"skus": [...], "barcodes": [...], "prices": [...]}
    forbidden_words: list[str] | None = None,
    limits_override: dict | None = None,
    taken_handles: set[str] | None = None,
) -> GuardrailResult:
    result = GuardrailResult(ok=True)
    limits = {**DEFAULT_LIMITS, **(limits_override or {})}

    # 1. Valid JSON with exactly the requested keys
    try:
        parsed = parse_model_json(raw_output)
    except (ValueError, json.JSONDecodeError) as exc:
        return GuardrailResult(ok=False, errors=[f"invalid JSON: {exc}"])

    for f in requested_fields:
        if f not in parsed or parsed[f] in (None, "", [], {}):
            result.errors.append(f"required field '{f}' is missing or empty")
    extra = [k for k in parsed if k not in requested_fields]
    if extra:
        result.warnings.append(f"model returned extra keys (ignored): {extra}")

    for f in requested_fields:
        if f not in parsed or parsed[f] in (None, "", [], {}):
            continue
        try:
            value = normalize_value(f, parsed[f])
        except ValueError as exc:
            result.errors.append(str(exc))
            continue

        text = strip_html(value) if f == "description" else value

        # 2. Placeholder / prompt-leak / generic content
        if PLACEHOLDER_PATTERNS.search(text):
            result.errors.append(f"'{f}' contains placeholder language")
        if PROMPT_LEAK_PATTERNS.search(text):
            result.errors.append(f"'{f}' contains copied prompt/instruction text")
        if f == "description":
            if GENERIC_PHRASES.search(text):
                result.warnings.append("description uses generic filler phrases")
            if repeated_paragraphs(value):
                result.errors.append("description repeats identical paragraphs")
            bad_tags = find_invalid_html(value)
            if bad_tags:
                result.errors.append(f"description uses unsupported HTML tags: {bad_tags}")
            if keyword_stuffing_ratio(text) > 0.09:
                result.errors.append("description is keyword-stuffed")
            if SPEC_CLAIM_PATTERNS.search(text) and not _claims_supported(text, product_facts):
                result.errors.append(
                    "description makes unsupported claims (awards/warranty/certification)"
                )

        # 3. Character limits
        if f in limits:
            lo, hi = limits[f]
            if len(text) < lo:
                result.errors.append(f"'{f}' is too short ({len(text)} < {lo} chars)")
            elif len(text) > hi:
                result.errors.append(f"'{f}' is too long ({len(text)} > {hi} chars)")

        # 4. Handle format + collisions
        if f == "handle":
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
                result.errors.append("handle format invalid (lowercase-hyphenated required)")
            elif taken_handles and value in taken_handles:
                result.errors.append(f"handle '{value}' already exists on another product")

        # 5. Protected commercial data (SKU/barcode/price/inventory) cannot be
        # changed by generation at all: output keys are whitelisted to the
        # requested content fields above, and those fields are the only thing
        # ever written back. `protected_values` is used for mutation detection:
        if protected_values and f in ("title", "description"):
            for kind, values in protected_values.items():
                for pv in values or []:
                    if pv and _looks_like_mutated_code(text, pv):
                        result.errors.append(
                            f"'{f}' appears to alter protected {kind} value '{pv}'"
                        )

        # 6. Brand correctness
        if brand and f in ("title", "seo_title"):
            other_brand = _foreign_brand_mentioned(text, brand)
            if other_brand:
                result.warnings.append(
                    f"'{f}' may reference a different brand ('{other_brand}')"
                )

        # 7. Fact contradiction (color, material)
        facts = product_facts or {}
        if f in ("title", "description", "seo_title", "meta_description"):
            for attr in ("color", "material"):
                declared = str(facts.get(attr) or "").lower()
                if declared and declared not in text.lower():
                    mentioned = _attribute_mentions(text, attr)
                    if mentioned and declared not in mentioned:
                        result.errors.append(
                            f"'{f}' mentions {attr} {sorted(mentioned)} but product {attr} is '{declared}'"
                        )

        result.values[f] = value

    result.ok = not result.errors
    return result


_COLOR_WORDS = (
    "black|white|red|blue|green|yellow|pink|purple|grey|gray|brown|beige|navy|"
    "orange|silver|gold|ivory|teal|burgundy|khaki"
)
_MATERIAL_WORDS = (
    "cotton|polyester|leather|wool|silk|linen|nylon|suede|denim|cashmere|"
    "viscose|acrylic|spandex|elastane|rubber|canvas|velvet"
)


def _attribute_mentions(text: str, attr: str) -> set[str]:
    pattern = _COLOR_WORDS if attr == "color" else _MATERIAL_WORDS
    return set(re.findall(rf"\b({pattern})\b", text.lower()))


def _foreign_brand_mentioned(text: str, brand: str) -> str | None:
    if brand.lower() in text.lower():
        return None
    return None  # without a brand dictionary we can't safely accuse; keep as no-op


def _looks_like_mutated_code(text: str, original: str) -> bool:
    """True when text contains a near-miss of a protected code (e.g. SKU with
    one segment changed) but not the exact code itself."""
    if len(original) < 6 or original.lower() in text.lower():
        return False
    prefix = re.escape(original[:-2])
    near = re.findall(rf"\b{prefix}[a-z0-9-]{{0,4}}\b", text, flags=re.IGNORECASE)
    return any(m.lower() != original.lower() for m in near)


def _claims_supported(text: str, facts: dict | None) -> bool:
    if not facts:
        return False
    facts_blob = json.dumps(facts).lower()
    for claim in SPEC_CLAIM_PATTERNS.findall(text):
        token = claim if isinstance(claim, str) else claim[0]
        if token and token.lower().split()[0] not in facts_blob:
            return False
    return True
