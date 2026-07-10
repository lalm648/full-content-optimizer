"""Import every model so Base.metadata sees all tables (Alembic + create_all)."""
from app.models.ai import AIModel, AIProvider, BrandGuideline, PromptTemplate, PromptVersion
from app.models.audit import AuditIssue, ContentAudit
from app.models.duplicates import DuplicateGroup, DuplicateGroupItem, MergeSuggestion
from app.models.generation import (
    ApprovalRecord,
    GeneratedField,
    GenerationJob,
    GenerationJobItem,
    QueueEvent,
)
from app.models.imports import ImportBatch, ImportFile, ImportRow
from app.models.jobs import ExportJob, HandleChange, ShopifyUpdateJob
from app.models.misc import ActivityLog, Notification, SystemSetting
from app.models.product import (
    Product,
    ProductContentVersion,
    ProductImage,
    ProductMetafield,
    ProductOption,
    ProductVariant,
)
from app.models.smart_worker import SmartWorkerRule, SmartWorkerRun
from app.models.store import ShopifyConnection, Store
from app.models.user import Permission, RefreshToken, Role, User, role_permissions

__all__ = [
    "AIModel", "AIProvider", "ActivityLog", "ApprovalRecord", "AuditIssue",
    "BrandGuideline", "ContentAudit", "DuplicateGroup", "DuplicateGroupItem",
    "ExportJob", "GeneratedField", "GenerationJob", "GenerationJobItem",
    "HandleChange", "ImportBatch", "ImportFile", "ImportRow", "MergeSuggestion",
    "Notification", "Permission", "Product", "ProductContentVersion",
    "ProductImage", "ProductMetafield", "ProductOption", "ProductVariant",
    "PromptTemplate", "PromptVersion", "QueueEvent", "RefreshToken", "Role",
    "ShopifyConnection", "ShopifyUpdateJob", "SmartWorkerRule", "SmartWorkerRun",
    "Store", "SystemSetting", "User", "role_permissions",
]
