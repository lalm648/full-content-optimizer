"""Status vocabularies. Stored as strings so migrations never fight PG enums."""
from enum import StrEnum


class UserRole(StrEnum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    CONTENT_MANAGER = "content_manager"
    SEO_SPECIALIST = "seo_specialist"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class ProductSource(StrEnum):
    SHOPIFY = "shopify"
    CSV = "csv"
    MANUAL = "manual"


class FieldStatus(StrEnum):
    """Per-field content lifecycle (spec §20)."""
    IMPORTED = "imported"
    SCANNED = "scanned"
    NEEDS_CONTENT = "needs_content"
    GENERATION_QUEUED = "generation_queued"
    GENERATING = "generating"
    GENERATED_DRAFT = "generated_draft"
    NEEDS_REVIEW = "needs_review"
    PARTIALLY_APPROVED = "partially_approved"
    APPROVED = "approved"
    REJECTED = "rejected"
    REGENERATION_REQUESTED = "regeneration_requested"
    READY_FOR_SHOPIFY = "ready_for_shopify"
    SHOPIFY_UPDATE_QUEUED = "shopify_update_queued"
    UPDATED_IN_SHOPIFY = "updated_in_shopify"
    SHOPIFY_UPDATE_FAILED = "shopify_update_failed"
    EXPORT_READY = "export_ready"
    ARCHIVED = "archived"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobItemStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    DEAD_LETTER = "dead_letter"


class GenerationField(StrEnum):
    TITLE = "title"
    DESCRIPTION = "description"
    BULLET_POINTS = "bullet_points"
    USP = "usp"
    SEO_TITLE = "seo_title"
    META_DESCRIPTION = "meta_description"
    HANDLE = "handle"
    IMAGE_ALT_TEXT = "image_alt_text"
    TAGS = "tags"
    PRODUCT_TYPE = "product_type"
    CATEGORY = "category"
    METAFIELDS = "metafields"
    SEARCH_SYNONYMS = "search_synonyms"


class IssueSeverity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    PASSED = "passed"


class DuplicateKind(StrEnum):
    EXACT_DUPLICATE = "exact_duplicate"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    VARIANT_SPLIT = "variant_split"
    SIMILAR_NOT_DUPLICATE = "similar_not_duplicate"
    DUPLICATE_CONTENT_ONLY = "duplicate_content_only"
    DUPLICATE_HANDLE = "duplicate_handle"
    DUPLICATE_SKU = "duplicate_sku"
    DUPLICATE_BARCODE = "duplicate_barcode"


class DuplicateResolution(StrEnum):
    UNRESOLVED = "unresolved"
    NOT_DUPLICATE = "not_duplicate"
    MERGED_AS_VARIANTS = "merged_as_variants"
    MERGED_CONTENT_ONLY = "merged_content_only"
    KEPT_BOTH = "kept_both"
    CONTENT_REPLACED = "content_replaced"


class ProviderKind(StrEnum):
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"
    HUGGINGFACE_INFERENCE = "huggingface_inference"
    HUGGINGFACE_TGI = "huggingface_tgi"
    VLLM = "vllm"
    LLAMACPP = "llamacpp"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    AZURE_OPENAI = "azure_openai"
    GOOGLE_GEMINI = "google_gemini"


class ProviderHealth(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    SLOW = "slow"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class SyncStatus(StrEnum):
    NEVER_SYNCED = "never_synced"
    SYNCING = "syncing"
    SYNCED = "synced"
    FAILED = "failed"
    PARTIAL = "partial"


class SmartWorkerMode(StrEnum):
    AUDIT_ONLY = "audit_only"
    AUTO_DRAFT = "auto_draft"


class ExportStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    VALIDATING = "validating"
    READY = "ready"                # validation passed — Shopify Ready
    READY_WITH_WARNINGS = "ready_with_warnings"
    BLOCKED = "blocked"            # critical validation failed
    FAILED = "failed"


class RowKind(StrEnum):
    PRODUCT = "product"
    VARIANT = "variant"
    IMAGE_ONLY = "image_only"
    UNKNOWN = "unknown"
