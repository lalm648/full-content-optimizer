"""Idempotent seed: roles/permissions, admin account, example store, AI
provider + models, prompt template, smart worker rule, demo products.

Run: python -m app.seed   (also runs automatically on `docker compose up`)
"""
import os
import sys

from sqlalchemy import select

from app.core.logging import configure_logging, get_logger
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import (
    AIModel,
    AIProvider,
    Permission,
    Product,
    ProductImage,
    ProductVariant,
    PromptTemplate,
    PromptVersion,
    Role,
    SmartWorkerRule,
    Store,
    User,
)
from app.models.enums import ProductSource, ProviderKind, UserRole
from app.services.ai.prompts import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_PROMPT
from app.workers.dispatch import dispatch

configure_logging()
logger = get_logger(__name__)

PERMISSIONS = {
    "*": "Everything (super administrator)",
    "products.read": "View products, audits, jobs and reports",
    "products.write": "Create/edit products and metadata",
    "imports.write": "Upload and import files",
    "generation.run": "Start and control generation jobs",
    "drafts.review": "Approve, reject and edit drafts",
    "duplicates.review": "Resolve duplicates and merges",
    "seo.write": "Run SEO/handle optimizations",
    "exports.run": "Create and download exports",
    "shopify.sync": "Trigger Shopify synchronization",
    "shopify.push": "Push approved content to Shopify",
    "stores.manage": "Manage stores and integrations",
    "models.manage": "Manage AI providers and models",
    "prompts.manage": "Manage prompt templates and guidelines",
    "settings.manage": "Change system settings",
    "users.manage": "Manage users and roles",
    "reports.read": "View analytical reports",
    "logs.read": "View activity logs",
}

ROLE_PERMISSIONS: dict[str, list[str]] = {
    UserRole.SUPER_ADMIN: ["*"],
    UserRole.ADMIN: [p for p in PERMISSIONS if p != "*"],
    UserRole.CONTENT_MANAGER: [
        "products.read", "products.write", "imports.write", "generation.run",
        "drafts.review", "exports.run", "seo.write", "reports.read",
        "duplicates.review", "shopify.sync",
    ],
    UserRole.SEO_SPECIALIST: [
        "products.read", "generation.run", "drafts.review", "seo.write",
        "exports.run", "reports.read",
    ],
    UserRole.REVIEWER: ["products.read", "drafts.review", "duplicates.review",
                        "reports.read"],
    UserRole.VIEWER: ["products.read", "reports.read"],
}

DEMO_PRODUCTS = [
    {
        "title": "Aurora Merino Wool Crewneck Sweater",
        "handle": "aurora-merino-wool-crewneck-sweater",
        "vendor": "Northwind Apparel",
        "product_type": "Sweaters",
        "category": "Apparel & Accessories > Clothing > Shirts & Tops",
        "tags": ["merino", "wool", "sweater", "winter"],
        "body_html": "<p>Knitted from 100% extra-fine merino wool, the Aurora "
                     "crewneck keeps its shape wash after wash. Naturally "
                     "breathable and odor-resistant.</p><ul><li>100% extra-fine "
                     "merino wool</li><li>Regular fit</li><li>Machine washable "
                     "(wool cycle)</li></ul>",
        "seo_title": "Aurora Merino Wool Crewneck Sweater | Northwind",
        "seo_description": "Extra-fine merino wool crewneck sweater. Breathable, "
                           "machine-washable, and built to keep its shape. Free returns.",
        "facts": {"material": "merino wool", "color": "navy", "gender": "men"},
        "variants": [
            {"sku": "NW-AUR-NVY-S", "price": "89.00", "option1": "S"},
            {"sku": "NW-AUR-NVY-M", "price": "89.00", "option1": "M"},
            {"sku": "NW-AUR-NVY-L", "price": "89.00", "option1": "L"},
        ],
        "images": [
            {"src": "https://cdn.example.com/aurora-front.jpg",
             "alt_text": "Navy merino wool crewneck sweater — front view"},
            {"src": "https://cdn.example.com/aurora-back.jpg", "alt_text": None},
        ],
    },
    {
        "title": "Trailhead 28L Hiking Backpack",
        "handle": "trailhead-28l",
        "vendor": "Summit Gear",
        "product_type": "Backpacks",
        "tags": ["hiking", "backpack"],
        "body_html": "",  # deliberately missing → audit demo
        "seo_title": None,
        "seo_description": None,
        "facts": {"color": "forest green", "capacity": "28L"},
        "variants": [{"sku": "SG-TRL-28-GRN", "price": "129.00", "option1": "One Size"}],
        "images": [{"src": "https://cdn.example.com/trailhead.jpg", "alt_text": None}],
    },
    {
        "title": "trailhead 28 l hiking backpack",   # near-duplicate demo
        "handle": "trailhead-28-l-hiking-backpack-1",
        "vendor": "Summit Gear",
        "product_type": "Backpacks",
        "tags": [],
        "body_html": "<p>Good quality backpack. High quality product.</p>",
        "seo_title": None,
        "seo_description": None,
        "facts": {},
        "variants": [{"sku": "SG-TRL-28-GRN-ALT", "price": "129.00", "option1": "One Size"}],
        "images": [],
    },
    {
        "title": "Cascade Insulated Water Bottle 750ml",
        "handle": "cascade-bottle-750",
        "vendor": "Summit Gear",
        "product_type": "Drinkware",
        "tags": ["bottle", "insulated"],
        "body_html": "<p>Coming soon</p>",   # placeholder → audit demo
        "seo_title": "Cascade Insulated Water Bottle 750ml — keeps drinks cold "
                     "24h and hot 12h, leakproof lid, BPA free stainless steel",
        "seo_description": "Bottle.",
        "facts": {"material": "stainless steel", "capacity": "750ml"},
        "variants": [
            {"sku": "SG-CAS-750-BLK", "price": "34.00", "option1": "Black"},
            {"sku": "SG-CAS-750-WHT", "price": "34.00", "option1": "White"},
        ],
        "images": [
            {"src": "https://cdn.example.com/cascade-black.jpg", "alt_text": "image"},
            {"src": "https://cdn.example.com/cascade-white.jpg", "alt_text": "image"},
        ],
    },
]


def seed() -> None:
    db = SessionLocal()
    try:
        # ── Permissions & roles ──────────────────────────────────────────
        perm_objs: dict[str, Permission] = {}
        for code, description in PERMISSIONS.items():
            perm = db.scalars(select(Permission).where(Permission.code == code)).first()
            if perm is None:
                perm = Permission(code=code, description=description)
                db.add(perm)
                db.flush()
            perm_objs[code] = perm

        role_objs: dict[str, Role] = {}
        for role_name, perm_codes in ROLE_PERMISSIONS.items():
            role = db.scalars(select(Role).where(Role.name == role_name)).first()
            if role is None:
                role = Role(name=role_name,
                            description=role_name.replace("_", " ").title())
                db.add(role)
                db.flush()
            role.permissions = [perm_objs[c] for c in perm_codes]
            role_objs[role_name] = role
        db.commit()

        # ── Admin account ────────────────────────────────────────────────
        admin_email = os.environ.get("SEED_ADMIN_EMAIL", "admin@example.com")
        admin_password = os.environ.get("SEED_ADMIN_PASSWORD", "ChangeMe!12345")
        admin = db.scalars(select(User).where(User.email == admin_email)).first()
        if admin is None:
            db.add(User(
                email=admin_email,
                full_name="Super Administrator",
                password_hash=hash_password(admin_password),
                role_id=role_objs[UserRole.SUPER_ADMIN].id,
            ))
            db.commit()
            logger.info("seed_admin_created", email=admin_email)

        # ── Example store ────────────────────────────────────────────────
        store = db.scalars(select(Store).where(Store.name == "Demo Store")).first()
        if store is None:
            store = Store(name="Demo Store")
            db.add(store)
            db.commit()

        # ── AI provider + models ─────────────────────────────────────────
        provider = db.scalars(
            select(AIProvider).where(AIProvider.name == "Local Ollama")).first()
        if provider is None:
            from app.core.config import settings
            provider = AIProvider(
                name="Local Ollama",
                kind=ProviderKind.OLLAMA,
                base_url=settings.default_ai_base_url,
                requests_per_minute=120,
                concurrent_requests=2,
            )
            db.add(provider)
            db.flush()
            db.add(AIModel(
                provider_id=provider.id,
                name=settings.default_ai_model,
                display_name="Llama 3.1 8B (local)",
                max_tokens=2048, temperature=0.6,
                supports_json_mode=True,
                is_default=True, fallback_priority=1,
            ))
            db.commit()

        # ── Default prompt template ──────────────────────────────────────
        template = db.scalars(select(PromptTemplate).where(
            PromptTemplate.name == "Default product content")).first()
        if template is None:
            template = PromptTemplate(
                name="Default product content",
                description="System default template used when a job specifies none.",
                is_system=True, current_version=1,
            )
            db.add(template)
            db.flush()
            db.add(PromptVersion(
                template_id=template.id, version=1,
                system_prompt=DEFAULT_SYSTEM_PROMPT,
                user_prompt=DEFAULT_USER_PROMPT,
                change_note="seeded default",
            ))
            db.commit()

        # ── Smart worker example rule ────────────────────────────────────
        rule = db.scalars(select(SmartWorkerRule).where(
            SmartWorkerRule.name == "Daily content gap scan")).first()
        if rule is None:
            db.add(SmartWorkerRule(
                name="Daily content gap scan",
                store_id=store.id,
                mode="audit_only",
                schedule="daily",
                checks=["missing_description", "missing_seo", "missing_alt_text",
                        "weak_title", "weak_handle"],
                fields_to_generate=["description", "seo_title", "meta_description"],
            ))
            db.commit()

        # ── Demo products ────────────────────────────────────────────────
        existing = db.scalars(
            select(Product).where(Product.store_id == store.id).limit(1)).first()
        if existing is None:
            for demo in DEMO_PRODUCTS:
                product = Product(
                    store_id=store.id,
                    source=ProductSource.MANUAL,
                    title=demo["title"],
                    handle=demo["handle"],
                    vendor=demo["vendor"],
                    brand=demo["vendor"],
                    product_type=demo["product_type"],
                    category=demo.get("category"),
                    tags=demo["tags"],
                    body_html=demo["body_html"] or None,
                    seo_title=demo["seo_title"],
                    seo_description=demo["seo_description"],
                    facts=demo["facts"],
                    status="active",
                )
                db.add(product)
                db.flush()
                for i, v in enumerate(demo["variants"]):
                    db.add(ProductVariant(product_id=product.id, position=i + 1, **v))
                for i, img in enumerate(demo["images"]):
                    db.add(ProductImage(product_id=product.id, position=i + 1, **img))
            db.commit()
            logger.info("seed_demo_products_created", count=len(DEMO_PRODUCTS))

            # Score the demo products so the dashboard has data on first login
            try:
                from app.workers.tasks.audits import audit_store
                dispatch(audit_store, str(store.id))
            except Exception:
                pass  # broker not up yet — beat/audit will cover it later

        logger.info("seed_completed")
    finally:
        db.close()


if __name__ == "__main__":
    try:
        seed()
    except Exception as exc:
        logger.error("seed_failed", error=str(exc))
        sys.exit(1)
