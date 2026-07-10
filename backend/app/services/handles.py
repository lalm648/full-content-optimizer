"""URL handle generation and quality analysis (spec §17)."""
import re

from unidecode import unidecode

MAX_HANDLE_LENGTH = 70

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in",
    "is", "it", "its", "of", "on", "or", "our", "that", "the", "this", "to",
    "was", "will", "with", "you", "your", "new", "buy", "cheap", "best", "online",
}

_MODEL_NUMBER_RE = re.compile(r"^[a-z0-9]*\d[a-z0-9-]*$")  # tokens like ax200, 550-b


def slugify(text: str, max_length: int = MAX_HANDLE_LENGTH) -> str:
    """Lowercase, transliterated, hyphenated slug. Never cuts mid-word."""
    text = unidecode(text or "").lower()
    text = re.sub(r"['’‘]", "", text)          # apostrophes vanish, don't split
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    if len(text) <= max_length:
        return text
    cut = text[: max_length + 1]
    if "-" in cut:
        cut = cut[: cut.rfind("-")]
    return cut.strip("-")


def generate_handle(
    title: str,
    brand: str | None = None,
    product_type: str | None = None,
    attributes: dict | None = None,
    max_length: int = MAX_HANDLE_LENGTH,
) -> str:
    """Build a handle from the best available product signals.

    Keeps brand and model-number tokens, drops stop words and filler,
    appends distinguishing attributes (color) when space allows.
    """
    parts: list[str] = []
    if brand:
        parts.append(brand)
    parts.append(title or "")
    base_tokens: list[str] = []
    seen: set[str] = set()
    for part in parts:
        for token in slugify(part, max_length=500).split("-"):
            if not token or token in seen:
                continue
            # keep model numbers even if short; drop stop words otherwise
            if token in STOP_WORDS and not _MODEL_NUMBER_RE.match(token):
                continue
            seen.add(token)
            base_tokens.append(token)

    if not base_tokens and product_type:
        base_tokens = [t for t in slugify(product_type, 500).split("-") if t]

    handle = "-".join(base_tokens)
    color = (attributes or {}).get("color")
    if color:
        color_slug = slugify(str(color), 30)
        if color_slug and color_slug not in seen and len(handle) + len(color_slug) + 1 <= max_length:
            handle = f"{handle}-{color_slug}"

    return slugify(handle, max_length) or "product"


def dedupe_handle(handle: str, taken: set[str], max_length: int = MAX_HANDLE_LENGTH) -> str:
    """Collision-safe variant: append -2, -3… trimming the base if needed."""
    if handle not in taken:
        return handle
    n = 2
    while True:
        suffix = f"-{n}"
        base = handle[: max_length - len(suffix)].rstrip("-")
        candidate = f"{base}{suffix}"
        if candidate not in taken:
            return candidate
        n += 1


def analyze_handle(handle: str | None, title: str | None, sku: str | None) -> list[str]:
    """Return issue codes for a handle (empty list = healthy)."""
    issues: list[str] = []
    if not handle:
        return ["missing_handle"]
    if handle != handle.lower():
        issues.append("invalid_handle_format")
    if not re.fullmatch(r"[a-z0-9-]+", handle):
        issues.append("invalid_handle_format")
    if len(handle) > MAX_HANDLE_LENGTH:
        issues.append("handle_too_long")
    if re.fullmatch(r"[\d-]+", handle):
        issues.append("numeric_only_handle")
    if sku and slugify(sku) == handle:
        issues.append("handle_from_sku_only")
    tokens = [t for t in handle.split("-") if t]
    stop_count = sum(1 for t in tokens if t in STOP_WORDS)
    if tokens and stop_count / len(tokens) > 0.34:
        issues.append("handle_has_stop_words")
    if title and len(tokens) == 1 and not _MODEL_NUMBER_RE.match(tokens[0]) and len(tokens[0]) < 4:
        issues.append("weak_handle")
    return issues
