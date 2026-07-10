"""FastAPI dependencies: authentication, RBAC, rate limiting, pagination."""
from __future__ import annotations

import uuid
from typing import Annotated

import jwt
import redis.asyncio as aioredis
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)

_redis: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    token: str | None = credentials.credentials if credentials else None
    if token is None:
        token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = decode_token(token, "access")
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    user = await db.get(User, uuid.UUID(payload["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DB = Annotated[AsyncSession, Depends(get_db)]


def require_permission(*codes: str):
    """Route guard: the user's role must hold one of the given permissions."""
    async def checker(user: CurrentUser) -> User:
        if any(user.has_permission(code) for code in codes):
            return user
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Missing permission: {' or '.join(codes)}",
        )
    return Depends(checker)


async def rate_limit(request: Request) -> None:
    """Sliding-window per-IP limiter backed by Redis."""
    if settings.rate_limit_per_minute <= 0:
        return
    client_ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    key = f"ratelimit:{client_ip}:{request.url.path.split('/')[2] if request.url.path.count('/') > 1 else 'root'}"
    r = get_redis()
    current = await r.incr(key)
    if current == 1:
        await r.expire(key, 60)
    if current > settings.rate_limit_per_minute:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded")


class PageParams(BaseModel):
    page: int = 1
    page_size: int = 50
    sort_by: str | None = None
    sort_dir: str = "desc"

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_params(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    sort_by: str | None = Query(None),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
) -> PageParams:
    return PageParams(page=page, page_size=page_size, sort_by=sort_by, sort_dir=sort_dir)


Page = Annotated[PageParams, Depends(page_params)]


def paged_response(items: list, total: int, params: PageParams) -> dict:
    return {
        "items": items,
        "total": total,
        "page": params.page,
        "page_size": params.page_size,
        "pages": max(1, -(-total // params.page_size)),
    }
