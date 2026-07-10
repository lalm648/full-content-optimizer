"""User & role management (Super Admin / Admin)."""
import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Page, paged_response, require_permission
from app.core.security import hash_password
from app.models.user import Role, User
from app.services.activity import log_activity

router = APIRouter(prefix="/api/users", tags=["users"])


def _serialize(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.name,
        "role_id": str(user.role_id),
        "is_active": user.is_active,
        "totp_enabled": user.totp_enabled,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "created_at": user.created_at.isoformat(),
    }


@router.get("", dependencies=[require_permission("users.manage")])
async def list_users(db: DB, page: Page):
    total = (await db.execute(select(func.count()).select_from(User))).scalar() or 0
    users = (await db.scalars(
        select(User).order_by(User.created_at.desc())
        .offset(page.offset).limit(page.page_size)
    )).all()
    return paged_response([_serialize(u) for u in users], total, page)


@router.get("/roles")
async def list_roles(db: DB, user: CurrentUser):
    roles = (await db.scalars(select(Role).order_by(Role.name))).all()
    return [
        {"id": str(r.id), "name": r.name, "description": r.description,
         "permissions": [p.code for p in r.permissions]}
        for r in roles
    ]


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = ""
    password: str = Field(min_length=10, max_length=256)
    role_id: uuid.UUID


@router.post("", status_code=201, dependencies=[require_permission("users.manage")])
async def create_user(body: UserCreate, db: DB, actor: CurrentUser):
    existing = (await db.scalars(select(User).where(User.email == body.email.lower()))).first()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    role = await db.get(Role, body.role_id)
    if role is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown role")
    if role.name == "super_admin" and actor.role.name != "super_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only a super administrator can create super administrators")
    user = User(
        email=body.email.lower(), full_name=body.full_name,
        password_hash=hash_password(body.password), role_id=body.role_id,
    )
    db.add(user)
    await db.flush()
    await log_activity(db, "user_created", user_id=actor.id, user_email=actor.email,
                       entity_type="user", entity_id=user.id,
                       new_value=user.email)
    await db.commit()
    await db.refresh(user)
    return _serialize(user)


class UserUpdate(BaseModel):
    full_name: str | None = None
    role_id: uuid.UUID | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)


@router.patch("/{user_id}", dependencies=[require_permission("users.manage")])
async def update_user(user_id: uuid.UUID, body: UserUpdate, db: DB, actor: CurrentUser):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.role.name == "super_admin" and actor.role.name != "super_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only a super administrator can modify super administrators")
    before = _serialize(user)
    if body.full_name is not None:
        user.full_name = body.full_name
    if body.role_id is not None:
        role = await db.get(Role, body.role_id)
        if role is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown role")
        if role.name == "super_admin" and actor.role.name != "super_admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Cannot grant super_admin")
        user.role_id = body.role_id
    if body.is_active is not None:
        if user.id == actor.id and not body.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot deactivate yourself")
        user.is_active = body.is_active
    if body.password:
        user.password_hash = hash_password(body.password)
    await log_activity(db, "user_updated", user_id=actor.id, user_email=actor.email,
                       entity_type="user", entity_id=user.id,
                       original_value=str(before), detail={"fields": list(body.model_dump(exclude_none=True))})
    await db.commit()
    await db.refresh(user)
    return _serialize(user)
