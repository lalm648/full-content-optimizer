"""Content quality audit engine (spec §7).

Pure functions over an in-memory product snapshot so the engine is trivially
unit-testable and can run inside workers over 100k products without ORM
round-trips per check. Duplicate checks that need corpus context (duplicate
titles/handles/SKUs across the store) receive prebuilt lookup sets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from selectolax.parser import HTMLParser

ENGINE_VERSION = "1"

PLACEHOLDER_PATTERNS = re.compile(
    r"\b(lorem ipsum|placeholder|coming soon|todo|tbd|description here|"
    r"insert (text|description)|xxx+|n/?a)\b",
    re.IGNORECASE,
)
GENERIC_PHRASES = re.compile(
    r"\b(high quality product|great product|good quality|best price|"
    r"you will love|perfect for (everyone|anyone)|must have item)\b",
    re.IGNORECASE,
)
AI_BOILERPLATE = re.compile(
    r"\b(introducing the|elevate your|look no further|in conclusion|"
    r"whether you'?re .{0,60} or .{0,60}, this)\b",
    re.IGNORECASE,
)
ALLOWED_HTML_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "ul", "ol", "li", "h1", "h2",
    "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tr", "td", "th",
    "span", "div", "a", "img", "blockquote", "hr", "sup", "sub", "small",
    "-text",  # selectolax text node
}

SEVERITY_WEIGHT = {"critical": 12.0, "high": 7.0, "medium": 3.5, "low": 1.5}


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    field_name: str | None = None
    detail: dict | None = None


@dataclass
class ProductSnapshot:
    """Plain-data view of a product for auditing."""
    id: str
    title: str | None = None
    body_html: str | None = None
    vendor: str | None = None
    brand: str | None = None
    product_type: str | None = None
    category: str | None = None
    tags: list[str] = field(default_factory=list)
    handle: str | None = None
    seo_title: str | None = None
    seo_description: str | None = None
    facts: dict = field(default_factory=dict)
    images: list[dict] = field(default_factory=list)      # {src, alt_text}
    variants: list[dict] = field(default_factory=list)    # {sku, barcode, option1..3}
    metafields_count: int = 0


@dataclass
class CorpusIndex:
    """Store-wide lookups for duplicate checks. Values are occurrence counts."""
    title_counts: dict[str, int] = field(default_factory=dict)
    description_counts: dict[str, int] = field(default_factory=dict)
    seo_title_counts: dict[str, int] = field(default_factory=dict)
    meta_description_counts: dict[str, int] = field(default_factory=dict)
    handle_counts: dict[str, int] = field(default_factory=dict)
    sku_counts: dict[str, int] = field(default_factory=dict)
    barcode_counts: dict[str, int] = field(default_factory=dict)


@dataclass
class AuditResult:
    overall_score: float
    seo_score: float
    completeness_score: float
    uniqueness_score: float
    readability_score: float
    conversion_score: float
    technical_score: float
    image_score: float
    issues: list[Issue]

    def severity_counts(self) -> dict[str, int]:
        counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for issue in self.issues:
            if issue.severity in counts:
                counts[issue.severity] += 1
        return counts


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def strip_html(html: str | None) -> str:
    if not html:
        return ""
    try:
        text = HTMLParser(html).text(separator=" ")
    except Exception:
        text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"[.!?]+\s+", text) if s.strip()]


def _syllable_estimate(word: str) -> int:
    word = word.lower()
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups)
    if word.endswith("e") and count > 1:
        count -= 1
    return max(1, count)


def flesch_reading_ease(text: str) -> float:
    words = re.findall(r"[a-zA-Z']+", text)
    sentences = _sentences(text)
    if not words or not sentences:
        return 0.0
    syllables = sum(_syllable_estimate(w) for w in words)
    score = 206.835 - 1.015 * (len(words) / len(sentences)) - 84.6 * (syllables / len(words))
    return max(0.0, min(100.0, score))


def keyword_stuffing_ratio(text: str) -> float:
    """Max single-token share among tokens. A term must repeat at least 5
    times before it counts — short copy naturally repeats the product noun."""
    tokens = [t.lower() for t in re.findall(r"[a-zA-Z]{4,}", text)]
    if len(tokens) < 20:
        return 0.0
    counts: dict[str, int] = {}
    for t in tokens:
        counts[t] = counts.get(t, 0) + 1
    top = max(counts.values())
    if top < 5:
        return 0.0
    return top / len(tokens)


def find_invalid_html(html: str) -> list[str]:
    if not html:
        return []
    bad: set[str] = set()
    try:
        tree = HTMLParser(html)
        for node in tree.root.traverse(include_text=False):
            tag = node.tag
            if tag in ("html", "head", "body"):
                continue
            if tag not in ALLOWED_HTML_TAGS:
                bad.add(tag)
    except Exception:
        bad.add("unparseable")
    return sorted(bad)


def repeated_paragraphs(html: str) -> bool:
    text_blocks = [_norm(strip_html(p)) for p in re.split(r"</p>|<br\s*/?>", html or "")]
    seen: set[str] = set()
    for block in text_blocks:
        if len(block) < 40:
            continue
        if block in seen:
            return True
        seen.add(block)
    return False


def audit_product(p: ProductSnapshot, corpus: CorpusIndex | None = None) -> AuditResult:
    corpus = corpus or CorpusIndex()
    issues: list[Issue] = []

    def add(code: str, severity: str, message: str, field_name: str | None = None,
            detail: dict | None = None) -> None:
        issues.append(Issue(code, severity, message, field_name, detail))

    title = (p.title or "").strip()
    desc_text = strip_html(p.body_html)
    desc_words = _word_count(desc_text)

    # ── Title ────────────────────────────────────────────────────────────
    if not title:
        add("missing_title", "critical", "Product has no title.", "title")
    else:
        if len(title) < 15:
            add("short_title", "high", f"Title is only {len(title)} characters.", "title")
        elif len(title) > 120:
            add("long_title", "medium", f"Title is {len(title)} characters (max recommended 80–120).", "title")
        if title.isupper():
            add("weak_title", "medium", "Title is all uppercase.", "title")
        elif len(title.split()) < 3:
            add("weak_title", "medium", "Title has fewer than three words.", "title")
        if corpus.title_counts.get(_norm(title), 0) > 1:
            add("duplicate_title", "high", "Another product has the same title.", "title")

    # ── Description ─────────────────────────────────────────────────────
    if not desc_text:
        add("missing_description", "critical", "Product has no description.", "description")
    else:
        if desc_words < 30:
            add("short_description", "high", f"Description has only {desc_words} words.", "description")
        if PLACEHOLDER_PATTERNS.search(desc_text):
            add("placeholder_content", "critical", "Description contains placeholder text.", "description")
        if GENERIC_PHRASES.search(desc_text):
            add("generic_description", "medium", "Description uses generic filler phrases.", "description")
        if AI_BOILERPLATE.search(desc_text):
            add("ai_like_content", "low", "Description contains AI-boilerplate phrasing.", "description")
        if desc_words >= 60 and not re.search(r"<li|•|\n\s*[-*]", p.body_html or ""):
            add("missing_bullet_points", "low", "Long description has no bullet points.", "description")
        stuffing = keyword_stuffing_ratio(desc_text)
        if stuffing > 0.09:
            add("keyword_stuffing", "medium",
                f"One term makes up {stuffing:.0%} of the description.", "description")
        if corpus.description_counts.get(_norm(desc_text)[:500], 0) > 1:
            add("duplicate_description", "high", "Another product has the same description.", "description")
        if repeated_paragraphs(p.body_html or ""):
            add("repetitive_content", "medium", "Description repeats identical paragraphs.", "description")
        bad_tags = find_invalid_html(p.body_html or "")
        if bad_tags:
            add("broken_html", "medium", f"Description uses unsupported HTML: {', '.join(bad_tags)}.",
                "description", {"tags": bad_tags})
        brand = p.brand or p.vendor
        if brand and desc_words >= 40 and brand.lower() not in desc_text.lower():
            add("missing_brand_in_description", "low",
                f"Description never mentions the brand '{brand}'.", "description")
        # Contradiction check against structured facts
        color = (p.facts or {}).get("color")
        if color and desc_words >= 30:
            colors_mentioned = re.findall(
                r"\b(black|white|red|blue|green|yellow|pink|purple|grey|gray|brown|beige|navy|orange)\b",
                desc_text.lower(),
            )
            if colors_mentioned and str(color).lower() not in colors_mentioned:
                add("contradicts_product_data", "high",
                    f"Description mentions colors {sorted(set(colors_mentioned))} but product color is '{color}'.",
                    "description")

    # ── SEO ──────────────────────────────────────────────────────────────
    if not (p.seo_title or "").strip():
        add("missing_seo_title", "high", "SEO title is empty.", "seo_title")
    else:
        st = p.seo_title.strip()
        if len(st) > 70:
            add("seo_title_too_long", "medium", f"SEO title is {len(st)} characters (recommended ≤60).", "seo_title")
        elif len(st) < 30:
            add("seo_title_too_short", "low", f"SEO title is {len(st)} characters (recommended ≥50).", "seo_title")
        if corpus.seo_title_counts.get(_norm(st), 0) > 1:
            add("duplicate_seo_title", "medium", "Another product has the same SEO title.", "seo_title")

    if not (p.seo_description or "").strip():
        add("missing_meta_description", "high", "Meta description is empty.", "meta_description")
    else:
        md = p.seo_description.strip()
        if len(md) > 170:
            add("meta_description_too_long", "medium",
                f"Meta description is {len(md)} characters (recommended ≤160).", "meta_description")
        elif len(md) < 80:
            add("meta_description_too_short", "low",
                f"Meta description is {len(md)} characters (recommended ≥120).", "meta_description")
        if corpus.meta_description_counts.get(_norm(md), 0) > 1:
            add("duplicate_meta_description", "medium",
                "Another product has the same meta description.", "meta_description")

    # ── Handle ───────────────────────────────────────────────────────────
    from app.services.handles import analyze_handle  # local import avoids cycle
    sku0 = p.variants[0].get("sku") if p.variants else None
    for code in analyze_handle(p.handle, p.title, sku0):
        severity = {
            "missing_handle": "critical",
            "invalid_handle_format": "high",
            "numeric_only_handle": "medium",
            "handle_too_long": "low",
            "handle_from_sku_only": "medium",
            "handle_has_stop_words": "low",
            "weak_handle": "medium",
        }.get(code, "low")
        add(code, severity, f"URL handle issue: {code.replace('_', ' ')}.", "handle")
    if p.handle and corpus.handle_counts.get(p.handle, 0) > 1:
        add("duplicate_handle", "critical", "Another product uses the same handle.", "handle")

    # ── Taxonomy / structure ─────────────────────────────────────────────
    if not (p.product_type or "").strip():
        add("missing_product_type", "medium", "Product type is empty.", "product_type")
    if not (p.vendor or "").strip():
        add("missing_vendor", "medium", "Vendor is empty.", "vendor")
    if not (p.category or "").strip():
        add("missing_category", "medium", "Product is not assigned to a category.", "category")
    if not p.tags:
        add("missing_tags", "medium", "Product has no tags.", "tags")
    if p.metafields_count == 0:
        add("missing_metafields", "low", "Product has no structured metafields.", "metafields")

    facts = p.facts or {}
    for key, code in (("color", "missing_color"), ("material", "missing_material"),
                      ("size", "missing_size")):
        if not facts.get(key):
            add(code, "low", f"Structured attribute '{key}' is missing.", "facts")

    # ── Images ───────────────────────────────────────────────────────────
    if not p.images:
        add("missing_images", "high", "Product has no images.", "images")
    else:
        alts = [(img.get("alt_text") or "").strip() for img in p.images]
        missing = sum(1 for a in alts if not a)
        if missing:
            add("missing_alt_text", "high",
                f"{missing} of {len(alts)} images have no ALT text.", "image_alt_text",
                {"missing": missing, "total": len(alts)})
        non_empty = [a.lower() for a in alts if a]
        if len(non_empty) != len(set(non_empty)):
            add("duplicate_alt_text", "medium", "Multiple images share the same ALT text.", "image_alt_text")
        generic = [a for a in non_empty if re.fullmatch(r"(image|photo|picture|img|product( image)?)\d*", a)]
        if generic:
            add("generic_alt_text", "medium", "Some ALT texts are generic (e.g. 'image').", "image_alt_text")

    # ── Variants ─────────────────────────────────────────────────────────
    skus = [v.get("sku") for v in p.variants if v.get("sku")]
    if len(skus) != len(set(skus)):
        add("duplicate_sku", "critical", "Two variants share the same SKU.", "variants")
    barcodes = [v.get("barcode") for v in p.variants if v.get("barcode")]
    if len(barcodes) != len(set(barcodes)):
        add("duplicate_barcode", "high", "Two variants share the same barcode.", "variants")
    opt_keys = [
        (v.get("option1"), v.get("option2"), v.get("option3")) for v in p.variants
    ]
    if len(opt_keys) != len(set(opt_keys)) and len(p.variants) > 1:
        add("suspicious_variant_duplication", "high",
            "Multiple variants have identical option values.", "variants")
    for sku in set(skus):
        if corpus.sku_counts.get(sku, 0) > 1:
            add("sku_shared_across_products", "high",
                f"SKU '{sku}' appears on another product (possible variant split).", "variants")
            break

    # ── Scores ───────────────────────────────────────────────────────────
    def bucket_score(codes: set[str]) -> float:
        penalty = sum(
            SEVERITY_WEIGHT.get(i.severity, 1.0) for i in issues if i.code in codes
        )
        return max(0.0, round(100.0 - penalty * 2.2, 1))

    seo_codes = {
        "missing_seo_title", "seo_title_too_long", "seo_title_too_short",
        "duplicate_seo_title", "missing_meta_description", "meta_description_too_long",
        "meta_description_too_short", "duplicate_meta_description", "missing_handle",
        "weak_handle", "duplicate_handle", "invalid_handle_format", "keyword_stuffing",
        "handle_has_stop_words", "handle_too_long", "numeric_only_handle",
        "handle_from_sku_only",
    }
    completeness_codes = {
        "missing_title", "missing_description", "short_description", "short_title",
        "missing_product_type", "missing_vendor", "missing_category", "missing_tags",
        "missing_metafields", "missing_color", "missing_material", "missing_size",
        "missing_images",
    }
    uniqueness_codes = {
        "duplicate_title", "duplicate_description", "duplicate_seo_title",
        "duplicate_meta_description", "duplicate_handle", "duplicate_alt_text",
        "repetitive_content",
    }
    conversion_codes = {
        "generic_description", "missing_bullet_points", "placeholder_content",
        "ai_like_content", "weak_title", "missing_brand_in_description",
    }
    technical_codes = {
        "broken_html", "duplicate_sku", "duplicate_barcode",
        "suspicious_variant_duplication", "sku_shared_across_products",
        "contradicts_product_data",
    }
    image_codes = {"missing_images", "missing_alt_text", "duplicate_alt_text", "generic_alt_text"}

    readability = flesch_reading_ease(desc_text) if desc_text else 0.0
    # Map Flesch (0–100, ~60 is good for commerce copy) onto a 0–100 quality score
    readability_score = round(min(100.0, readability * 1.4), 1) if desc_text else 0.0

    seo = bucket_score(seo_codes)
    completeness = bucket_score(completeness_codes)
    uniqueness = bucket_score(uniqueness_codes)
    conversion = bucket_score(conversion_codes)
    technical = bucket_score(technical_codes)
    image = bucket_score(image_codes)

    overall = round(
        seo * 0.22 + completeness * 0.24 + uniqueness * 0.14 + readability_score * 0.08
        + conversion * 0.14 + technical * 0.10 + image * 0.08, 1
    )

    return AuditResult(
        overall_score=overall,
        seo_score=seo,
        completeness_score=completeness,
        uniqueness_score=uniqueness,
        readability_score=readability_score,
        conversion_score=conversion,
        technical_score=technical,
        image_score=image,
        issues=issues,
    )


def build_corpus_index(rows: list[dict]) -> CorpusIndex:
    """rows: [{title, description_text, seo_title, seo_description, handle, skus[], barcodes[]}]"""
    idx = CorpusIndex()

    def bump(d: dict[str, int], key: str | None) -> None:
        if key:
            d[key] = d.get(key, 0) + 1

    for r in rows:
        bump(idx.title_counts, _norm(r.get("title")))
        bump(idx.description_counts, _norm(r.get("description_text"))[:500] or None)
        bump(idx.seo_title_counts, _norm(r.get("seo_title")))
        bump(idx.meta_description_counts, _norm(r.get("seo_description")))
        bump(idx.handle_counts, r.get("handle"))
        for sku in r.get("skus") or []:
            bump(idx.sku_counts, sku)
        for bc in r.get("barcodes") or []:
            bump(idx.barcode_counts, bc)
    return idx
