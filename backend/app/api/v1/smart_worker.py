"""Smart AI Worker rules and run dashboard (spec §21)."""
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.models.enums import SmartWorkerMode
from app.models.smart_worker import SmartWorkerRule, SmartWorkerRun
from app.services.activity import log_activity
from app.workers.dispatch import dispatch

router = APIRouter(prefix="/api/smart-worker", tags=["smart-worker"])

VALID_CHECKS = {
    "missing_description", "missing_seo", "missing_alt_text", "weak_title",
    "weak_handle", "low_score", "missing_category", "stale_products",
    "failed_shopify_updates",
}


def _rule_row(r: SmartWorkerRule) -> dict:
    return {
        "id": str(r.id), "name": r.name,
        "store_id": str(r.store_id) if r.store_id else None,
        "mode": r.mode, "schedule": r.schedule, "is_active": r.is_active,
        "checks": r.checks, "min_score_threshold": r.min_score_threshold,
        "stale_days": r.stale_days, "max_drafts_per_run": r.max_drafts_per_run,
        "fields_to_generate": r.fields_to_generate,
        "ai_model_id": str(r.ai_model_id) if r.ai_model_id else None,
        "auto_publish_enabled": r.auto_publish_enabled,
        "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
    }


@router.get("/rules", dependencies=[require_permission("products.read")])
async def list_rules(db: DB):
    rules = (await db.scalars(
        select(SmartWorkerRule).order_by(SmartWorkerRule.created_at))).all()
    return [_rule_row(r) for r in rules]


class RuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    store_id: uuid.UUID | None = None
    mode: SmartWorkerMode = SmartWorkerMode.AUDIT_ONLY
    schedule: str = Field(default="daily", pattern="^(hourly|daily|weekly|manual)$")
    checks: list[str] = Field(min_length=1)
    min_score_threshold: float | None = Field(default=None, ge=0, le=100)
    stale_days: int | None = Field(default=None, ge=1, le=3650)
    max_drafts_per_run: int = Field(default=200, ge=1, le=5000)
    fields_to_generate: list[str] = []
    ai_model_id: uuid.UUID | None = None
    notify_user_ids: list[str] = []


@router.post("/rules", status_code=201, dependencies=[require_permission("settings.manage")])
async def create_rule(body: RuleCreate, db: DB, user: CurrentUser):
    invalid = set(body.checks) - VALID_CHECKS
    if invalid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Unknown checks: {sorted(invalid)}")
    rule = SmartWorkerRule(**body.model_dump())
    db.add(rule)
    await db.flush()
    await log_activity(db, "smart_worker_rule_created", user_id=user.id,
                       user_email=user.email, entity_type="smart_worker_rule",
                       entity_id=rule.id, new_value=body.name)
    await db.commit()
    return _rule_row(rule)


class RuleUpdate(BaseModel):
    name: str | None = None
    mode: SmartWorkerMode | None = None
    schedule: str | None = Field(default=None, pattern="^(hourly|daily|weekly|manual)$")
    is_active: bool | None = None
    checks: list[str] | None = None
    min_score_threshold: float | None = Field(default=None, ge=0, le=100)
    stale_days: int | None = Field(default=None, ge=1, le=3650)
    max_drafts_per_run: int | None = Field(default=None, ge=1, le=5000)
    fields_to_generate: list[str] | None = None
    ai_model_id: uuid.UUID | None = None
    auto_publish_enabled: bool | None = None


@router.patch("/rules/{rule_id}", dependencies=[require_permission("settings.manage")])
async def update_rule(rule_id: uuid.UUID, body: RuleUpdate, db: DB, user: CurrentUser):
    rule = await db.get(SmartWorkerRule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    data = body.model_dump(exclude_none=True)
    if "checks" in data:
        invalid = set(data["checks"]) - VALID_CHECKS
        if invalid:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Unknown checks: {sorted(invalid)}")
    # Enabling auto-publish is admin-only and heavily logged (spec §21)
    if data.get("auto_publish_enabled") and not user.has_permission("settings.manage"):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only administrators can enable auto-publish")
    for key, value in data.items():
        setattr(rule, key, value)
    await log_activity(db, "smart_worker_rule_updated", user_id=user.id,
                       user_email=user.email, entity_type="smart_worker_rule",
                       entity_id=rule.id, detail={"fields": list(data)})
    await db.commit()
    return _rule_row(rule)


@router.post("/rules/{rule_id}/run", status_code=202,
             dependencies=[require_permission("generation.run")])
async def run_rule_now(rule_id: uuid.UUID, db: DB, user: CurrentUser):
    rule = await db.get(SmartWorkerRule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    await log_activity(db, "smart_worker_manual_run", user_id=user.id,
                       user_email=user.email, entity_type="smart_worker_rule",
                       entity_id=rule.id)
    await db.commit()
    from app.workers.tasks.smart_worker import run_smart_worker_rule
    dispatch(run_smart_worker_rule, str(rule.id))
    return {"detail": "run started"}


@router.get("/runs", dependencies=[require_permission("products.read")])
async def list_runs(db: DB, page: Page, rule_id: uuid.UUID | None = None):
    clauses = []
    if rule_id:
        clauses.append(SmartWorkerRun.rule_id == rule_id)
    total = (await db.execute(
        select(func.count()).select_from(SmartWorkerRun).where(*clauses))).scalar() or 0
    runs = (await db.scalars(
        select(SmartWorkerRun).where(*clauses)
        .order_by(SmartWorkerRun.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([
        {"id": str(r.id), "rule_id": str(r.rule_id), "status": r.status,
         "products_scanned": r.products_scanned, "issues_found": r.issues_found,
         "drafts_generated": r.drafts_generated, "findings": r.findings,
         "errors": r.errors,
         "generation_job_id": str(r.generation_job_id) if r.generation_job_id else None,
         "started_at": r.started_at.isoformat() if r.started_at else None,
         "completed_at": r.completed_at.isoformat() if r.completed_at else None,
         "duration_seconds": r.duration_seconds}
        for r in runs
    ], total, page)
