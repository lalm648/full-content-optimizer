/**
 * Maps audit-engine issue codes to the field the AI can regenerate to fix
 * them. Drives the "Fix in bulk" actions on the Content Audit screen and the
 * per-field actions in the product drawer.
 */

export type IssueFix = {
  /** Human title shown in the issues table. */
  label: string;
  /** Generation field(s) that fix this issue. Empty = not AI-fixable. */
  fields: string[];
  /** Short explanation of what the fix does. */
  action: string;
};

export const ISSUE_CATALOG: Record<string, IssueFix> = {
  // ── Title ──────────────────────────────────────────────────────────────
  missing_title: { label: "Missing title", fields: ["title"], action: "Generate a product title" },
  short_title: { label: "Title too short", fields: ["title"], action: "Rewrite a fuller title" },
  long_title: { label: "Title too long", fields: ["title"], action: "Rewrite a tighter title" },
  weak_title: { label: "Weak title", fields: ["title"], action: "Rewrite a stronger title" },
  duplicate_title: { label: "Duplicate title", fields: ["title"], action: "Rewrite a unique title" },

  // ── Description ────────────────────────────────────────────────────────
  missing_description: { label: "Missing description", fields: ["description"], action: "Generate a full description" },
  short_description: { label: "Description too short", fields: ["description"], action: "Expand the description" },
  duplicate_description: { label: "Duplicate description", fields: ["description"], action: "Rewrite a unique description" },
  generic_description: { label: "Generic description", fields: ["description"], action: "Rewrite with specifics" },
  placeholder_content: { label: "Placeholder content", fields: ["description"], action: "Replace placeholder text" },
  ai_like_content: { label: "AI-boilerplate wording", fields: ["description"], action: "Rewrite naturally" },
  missing_bullet_points: { label: "No bullet points", fields: ["description", "bullet_points"], action: "Add structured bullets" },
  repetitive_content: { label: "Repeated paragraphs", fields: ["description"], action: "Rewrite without repetition" },
  broken_html: { label: "Broken HTML", fields: ["description"], action: "Regenerate clean HTML" },
  keyword_stuffing: { label: "Keyword stuffing", fields: ["description"], action: "Rewrite naturally" },
  missing_brand_in_description: { label: "Brand not mentioned", fields: ["description"], action: "Mention the brand" },
  contradicts_product_data: { label: "Contradicts product data", fields: ["description"], action: "Regenerate from facts" },

  // ── SEO ────────────────────────────────────────────────────────────────
  missing_seo_title: { label: "Missing SEO title", fields: ["seo_title"], action: "Generate an SEO title" },
  seo_title_too_long: { label: "SEO title too long", fields: ["seo_title"], action: "Shorten the SEO title" },
  seo_title_too_short: { label: "SEO title too short", fields: ["seo_title"], action: "Expand the SEO title" },
  duplicate_seo_title: { label: "Duplicate SEO title", fields: ["seo_title"], action: "Rewrite a unique SEO title" },
  missing_meta_description: { label: "Missing meta description", fields: ["meta_description"], action: "Generate a meta description" },
  meta_description_too_long: { label: "Meta description too long", fields: ["meta_description"], action: "Shorten it" },
  meta_description_too_short: { label: "Meta description too short", fields: ["meta_description"], action: "Expand it" },
  duplicate_meta_description: { label: "Duplicate meta description", fields: ["meta_description"], action: "Rewrite a unique one" },

  // ── Handle / URL ───────────────────────────────────────────────────────
  missing_handle: { label: "Missing URL handle", fields: ["handle"], action: "Generate a handle" },
  weak_handle: { label: "Weak URL handle", fields: ["handle"], action: "Generate a better handle" },
  duplicate_handle: { label: "Duplicate handle", fields: ["handle"], action: "Generate a unique handle" },
  invalid_handle_format: { label: "Invalid handle format", fields: ["handle"], action: "Regenerate a valid handle" },
  handle_too_long: { label: "Handle too long", fields: ["handle"], action: "Shorten the handle" },
  numeric_only_handle: { label: "Numeric-only handle", fields: ["handle"], action: "Generate a descriptive handle" },
  handle_from_sku_only: { label: "Handle is just the SKU", fields: ["handle"], action: "Generate a descriptive handle" },
  handle_has_stop_words: { label: "Handle has filler words", fields: ["handle"], action: "Clean up the handle" },

  // ── Images ─────────────────────────────────────────────────────────────
  missing_alt_text: { label: "Missing image ALT text", fields: ["image_alt_text"], action: "Generate ALT text" },
  duplicate_alt_text: { label: "Duplicate ALT text", fields: ["image_alt_text"], action: "Generate unique ALT text" },
  generic_alt_text: { label: "Generic ALT text", fields: ["image_alt_text"], action: "Generate specific ALT text" },

  // ── Taxonomy / structure ───────────────────────────────────────────────
  missing_tags: { label: "Missing tags", fields: ["tags"], action: "Generate tags" },
  missing_product_type: { label: "Missing product type", fields: ["product_type"], action: "Suggest a product type" },
  missing_category: { label: "Missing category", fields: ["category"], action: "Suggest a category" },
  missing_metafields: { label: "No structured metafields", fields: ["metafields"], action: "Suggest metafields" },

  // ── Not AI-fixable (view / manual resolution) ──────────────────────────
  missing_images: { label: "No images", fields: [], action: "Add product images manually" },
  missing_vendor: { label: "Missing vendor", fields: [], action: "Set the vendor manually" },
  missing_color: { label: "Missing color attribute", fields: [], action: "Add to product facts" },
  missing_material: { label: "Missing material attribute", fields: [], action: "Add to product facts" },
  missing_size: { label: "Missing size attribute", fields: [], action: "Add to product facts" },
  duplicate_sku: { label: "Duplicate SKU", fields: [], action: "Review variants manually" },
  duplicate_barcode: { label: "Duplicate barcode", fields: [], action: "Review variants manually" },
  suspicious_variant_duplication: { label: "Suspicious variant duplication", fields: [], action: "Review variants manually" },
  sku_shared_across_products: { label: "SKU on multiple products", fields: [], action: "Review in Duplicates" },
};

export function issueInfo(code: string): IssueFix {
  return (
    ISSUE_CATALOG[code] ?? {
      label: code.replace(/_/g, " "),
      fields: [],
      action: "Review manually",
    }
  );
}

/** Field metadata for the product drawer and bulk generation pickers. */
export const CONTENT_FIELDS: { key: string; label: string }[] = [
  { key: "title", label: "Title" },
  { key: "description", label: "Description" },
  { key: "bullet_points", label: "Bullet points" },
  { key: "usp", label: "USP" },
  { key: "seo_title", label: "SEO title" },
  { key: "meta_description", label: "Meta description" },
  { key: "handle", label: "URL handle" },
  { key: "image_alt_text", label: "Image ALT text" },
  { key: "tags", label: "Tags" },
  { key: "product_type", label: "Product type" },
  { key: "category", label: "Category" },
];
