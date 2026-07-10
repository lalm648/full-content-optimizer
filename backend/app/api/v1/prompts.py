"""Prompt templates (versioned) and brand guidelines (spec §14)."""
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, require_permission
from app.models.ai import BrandGuideline, PromptTemplate, PromptVersion
from app.services.activity import log_activity

router = APIRouter(prefix="/api/prompts", tags=["prompts"])


def _template_row(t: PromptTemplate) -> dict:
    return {
        "id": str(t.id),
        "name": t.name,
        "description": t.description,
        "field_name": t.field_name,
        "is_active": t.is_active,
        "is_system": t.is_system,
        "current_version": t.current_version,
        "versions": [
            {"version": v.version, "system_prompt": v.system_prompt,
             "user_prompt": v.user_prompt, "change_note": v.change_note,
             "created_at": v.created_at.isoformat()}
            for v in t.versions
        ],
    }


@router.get("/templates", dependencies=[require_permission("products.read")])
async def list_templates(db: DB):
    templates = (await db.scalars(
        select(PromptTemplate).order_by(PromptTemplate.name))).all()
    return [_template_row(t) for t in templates]


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = ""
    field_name: str | None = None
    system_prompt: str = Field(min_length=1)
    user_prompt: str = Field(min_length=1)


@router.post("/templates", status_code=201, dependencies=[require_permission("prompts.manage")])
async def create_template(body: TemplateCreate, db: DB, user: CurrentUser):
    existing = (await db.scalars(
        select(PromptTemplate).where(PromptTemplate.name == body.name))).first()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Template name already exists")
    template = PromptTemplate(name=body.name, description=body.description,
                              field_name=body.field_name, current_version=1)
    db.add(template)
    await db.flush()
    db.add(PromptVersion(template_id=template.id, version=1,
                         system_prompt=body.system_prompt,
                         user_prompt=body.user_prompt,
                         change_note="initial version", created_by=user.id))
    await log_activity(db, "prompt_template_created", user_id=user.id,
                       user_email=user.email, entity_type="prompt_template",
                       entity_id=template.id, new_value=body.name)
    await db.commit()
    await db.refresh(template)
    return _template_row(template)


class TemplateVersionCreate(BaseModel):
    system_prompt: str = Field(min_length=1)
    user_prompt: str = Field(min_length=1)
    change_note: str = ""


@router.post("/templates/{template_id}/versions", status_code=201,
             dependencies=[require_permission("prompts.manage")])
async def add_version(template_id: uuid.UUID, body: TemplateVersionCreate,
                      db: DB, user: CurrentUser):
    """Prompts are immutable — changes always create a new version."""
    template = await db.get(PromptTemplate, template_id)
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found")
    next_version = max((v.version for v in template.versions), default=0) + 1
    db.add(PromptVersion(template_id=template.id, version=next_version,
                         system_prompt=body.system_prompt,
                         user_prompt=body.user_prompt,
                         change_note=body.change_note, created_by=user.id))
    template.current_version = next_version
    await log_activity(db, "prompt_version_created", user_id=user.id,
                       user_email=user.email, entity_type="prompt_template",
                       entity_id=template.id,
                       detail={"version": next_version, "note": body.change_note})
    await db.commit()
    await db.refresh(template)
    return _template_row(template)


class TemplateActivateVersion(BaseModel):
    version: int


@router.post("/templates/{template_id}/activate-version",
             dependencies=[require_permission("prompts.manage")])
async def activate_version(template_id: uuid.UUID, body: TemplateActivateVersion,
                           db: DB, user: CurrentUser):
    template = await db.get(PromptTemplate, template_id)
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found")
    if not any(v.version == body.version for v in template.versions):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown version")
    template.current_version = body.version
    await db.commit()
    return _template_row(template)


# ── Brand guidelines ─────────────────────────────────────────────────────────

guidelines_router = APIRouter(prefix="/api/guidelines", tags=["guidelines"])


def _guideline_row(g: BrandGuideline) -> dict:
    return {
        "id": str(g.id), "name": g.name,
        "store_id": str(g.store_id) if g.store_id else None,
        "brand": g.brand, "vendor": g.vendor, "category": g.category,
        "product_type": g.product_type, "collection": g.collection,
        "country": g.country, "language": g.language,
        "rules": g.rules, "is_active": g.is_active, "priority": g.priority,
        "created_at": g.created_at.isoformat(),
    }


@guidelines_router.get("", dependencies=[require_permission("products.read")])
async def list_guidelines(db: DB):
    guidelines = (await db.scalars(
        select(BrandGuideline).order_by(BrandGuideline.priority,
                                        BrandGuideline.name))).all()
    return [_guideline_row(g) for g in guidelines]


class GuidelineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    store_id: uuid.UUID | None = None
    brand: str | None = None
    vendor: str | None = None
    category: str | None = None
    product_type: str | None = None
    collection: str | None = None
    country: str | None = None
    language: str | None = None
    rules: dict = {}
    priority: int = 0


@guidelines_router.post("", status_code=201, dependencies=[require_permission("prompts.manage")])
async def create_guideline(body: GuidelineCreate, db: DB, user: CurrentUser):
    guideline = BrandGuideline(**body.model_dump())
    db.add(guideline)
    await db.flush()
    await log_activity(db, "brand_guideline_created", user_id=user.id,
                       user_email=user.email, entity_type="brand_guideline",
                       entity_id=guideline.id, new_value=body.name)
    await db.commit()
    return _guideline_row(guideline)


class GuidelineUpdate(BaseModel):
    name: str | None = None
    rules: dict | None = None
    is_active: bool | None = None
    priority: int | None = None


@guidelines_router.patch("/{guideline_id}", dependencies=[require_permission("prompts.manage")])
async def update_guideline(guideline_id: uuid.UUID, body: GuidelineUpdate,
                           db: DB, user: CurrentUser):
    guideline = await db.get(BrandGuideline, guideline_id)
    if guideline is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Guideline not found")
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(guideline, key, value)
    await log_activity(db, "brand_guideline_updated", user_id=user.id,
                       user_email=user.email, entity_type="brand_guideline",
                       entity_id=guideline.id)
    await db.commit()
    return _guideline_row(guideline)


@guidelines_router.delete("/{guideline_id}", status_code=204,
                          dependencies=[require_permission("prompts.manage")])
async def delete_guideline(guideline_id: uuid.UUID, db: DB, user: CurrentUser):
    guideline = await db.get(BrandGuideline, guideline_id)
    if guideline is None:
        return
    await log_activity(db, "brand_guideline_deleted", user_id=user.id,
                       user_email=user.email, entity_type="brand_guideline",
                       entity_id=guideline.id, original_value=guideline.name)
    await db.delete(guideline)
    await db.commit()
