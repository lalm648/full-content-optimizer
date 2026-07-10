"""Authentication: login (+ optional TOTP), refresh rotation, logout, password reset."""
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, rate_limit
from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    decrypt_secret,
    encrypt_secret,
    generate_totp_secret,
    hash_password,
    totp_uri,
    verify_password,
    verify_totp,
)
from app.models.user import RefreshToken, User
from app.services.activity import log_activity

router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(rate_limit)])

REFRESH_COOKIE = "refresh_token"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict


def _user_payload(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.name,
        "permissions": [p.code for p in user.role.permissions],
        "totp_enabled": user.totp_enabled,
    }


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 86400,
        path="/api/auth",
    )


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, response: Response, db: DB):
    user = (await db.scalars(select(User).where(User.email == body.email.lower()))).first()
    now = datetime.now(UTC)

    if user and user.locked_until and user.locked_until > now:
        raise HTTPException(
            status.HTTP_423_LOCKED,
            f"Account locked until {user.locked_until.isoformat()} after repeated failures.",
        )

    if user is None or not verify_password(body.password, user.password_hash):
        if user:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.login_max_attempts:
                user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
                user.failed_login_attempts = 0
            await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is disabled")

    if user.totp_enabled:
        if not body.totp_code:
            raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, "TOTP code required")
        secret = decrypt_secret(user.totp_secret_encrypted or "")
        if not verify_totp(secret, body.totp_code):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid TOTP code")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now

    refresh = create_refresh_token(str(user.id))
    payload = decode_token(refresh, "refresh")
    db.add(RefreshToken(
        user_id=user.id,
        jti=payload["jti"],
        expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        user_agent=(request.headers.get("user-agent") or "")[:512],
        ip_address=(request.client.host if request.client else "")[:64],
    ))
    await log_activity(db, "user_login", user_id=user.id, user_email=user.email,
                       entity_type="user", entity_id=user.id,
                       ip_address=request.client.host if request.client else None)
    await db.commit()

    access = create_access_token(str(user.id), user.role.name)
    _set_refresh_cookie(response, refresh)
    return TokenResponse(
        access_token=access,
        expires_in=settings.access_token_expire_minutes * 60,
        user=_user_payload(user),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(request: Request, response: Response, db: DB):
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No refresh token")
    try:
        payload = decode_token(token, "refresh")
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")

    stored = (await db.scalars(
        select(RefreshToken).where(RefreshToken.jti == payload["jti"])
    )).first()
    if stored is None or stored.revoked or stored.expires_at < datetime.now(UTC):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token revoked or expired")

    user = await db.get(User, uuid.UUID(payload["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")

    # Rotation: revoke old, issue new
    stored.revoked = True
    new_refresh = create_refresh_token(str(user.id))
    new_payload = decode_token(new_refresh, "refresh")
    db.add(RefreshToken(
        user_id=user.id, jti=new_payload["jti"],
        expires_at=datetime.fromtimestamp(new_payload["exp"], UTC),
        user_agent=stored.user_agent, ip_address=stored.ip_address,
    ))
    await db.commit()

    _set_refresh_cookie(response, new_refresh)
    return TokenResponse(
        access_token=create_access_token(str(user.id), user.role.name),
        expires_in=settings.access_token_expire_minutes * 60,
        user=_user_payload(user),
    )


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: DB):
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        try:
            payload = decode_token(token, "refresh")
            stored = (await db.scalars(
                select(RefreshToken).where(RefreshToken.jti == payload["jti"])
            )).first()
            if stored:
                stored.revoked = True
                await db.commit()
        except jwt.PyJWTError:
            pass
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth")


@router.get("/me")
async def me(user: CurrentUser):
    return _user_payload(user)


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=256)


@router.post("/change-password", status_code=204)
async def change_password(body: PasswordChangeRequest, user: CurrentUser, db: DB):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    await log_activity(db, "password_changed", user_id=user.id, user_email=user.email,
                       entity_type="user", entity_id=user.id)
    await db.commit()


class PasswordResetRequest(BaseModel):
    email: EmailStr


@router.post("/request-password-reset", status_code=202)
async def request_password_reset(body: PasswordResetRequest, db: DB):
    """Issues a reset token (logged for ops delivery; SMTP integration point).
    Responds 202 regardless, to avoid account enumeration."""
    user = (await db.scalars(select(User).where(User.email == body.email.lower()))).first()
    if user:
        token = secrets.token_urlsafe(48)
        user.password_reset_token = token
        user.password_reset_expires = datetime.now(UTC) + timedelta(hours=2)
        await log_activity(db, "password_reset_requested", user_id=user.id,
                           user_email=user.email, entity_type="user", entity_id=user.id)
        await db.commit()
    return {"detail": "If the account exists, a reset link has been issued."}


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str = Field(min_length=10, max_length=256)


@router.post("/reset-password", status_code=204)
async def reset_password(body: PasswordResetConfirm, db: DB):
    user = (await db.scalars(
        select(User).where(User.password_reset_token == body.token)
    )).first()
    if (user is None or user.password_reset_expires is None
            or user.password_reset_expires < datetime.now(UTC)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token")
    user.password_hash = hash_password(body.new_password)
    user.password_reset_token = None
    user.password_reset_expires = None
    user.failed_login_attempts = 0
    user.locked_until = None
    await log_activity(db, "password_reset_completed", user_id=user.id,
                       user_email=user.email, entity_type="user", entity_id=user.id)
    await db.commit()


@router.post("/totp/setup")
async def totp_setup(user: CurrentUser, db: DB):
    secret = generate_totp_secret()
    user.totp_secret_encrypted = encrypt_secret(secret)
    user.totp_enabled = False
    await db.commit()
    return {"secret": secret, "otpauth_uri": totp_uri(secret, user.email)}


class TotpVerifyRequest(BaseModel):
    code: str


@router.post("/totp/enable", status_code=204)
async def totp_enable(body: TotpVerifyRequest, user: CurrentUser, db: DB):
    if not user.totp_secret_encrypted:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Run TOTP setup first")
    if not verify_totp(decrypt_secret(user.totp_secret_encrypted), body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.totp_enabled = True
    await log_activity(db, "totp_enabled", user_id=user.id, user_email=user.email,
                       entity_type="user", entity_id=user.id)
    await db.commit()


@router.post("/totp/disable", status_code=204)
async def totp_disable(body: TotpVerifyRequest, user: CurrentUser, db: DB):
    if not user.totp_enabled:
        return
    if not verify_totp(decrypt_secret(user.totp_secret_encrypted or ""), body.code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.totp_enabled = False
    user.totp_secret_encrypted = None
    await log_activity(db, "totp_disabled", user_id=user.id, user_email=user.email,
                       entity_type="user", entity_id=user.id)
    await db.commit()
