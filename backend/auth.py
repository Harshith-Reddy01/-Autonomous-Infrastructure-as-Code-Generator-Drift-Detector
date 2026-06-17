"""OAuth2/OIDC + RBAC authentication."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
import bcrypt as _bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db import AuditLog, User, get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def hash_password(password: str) -> str:
    return _bcrypt.hashpw(password.encode(), _bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


def create_access_token(data: dict[str, Any], expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=settings.jwt_expiry_minutes))
    to_encode.update({"exp": expire, "iat": datetime.now(timezone.utc)})
    return jwt.encode(to_encode, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None


async def verify_oidc_token(token: str) -> dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{settings.oidc_issuer}/protocol/openid-connect/userinfo",
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 200:
                return response.json()
    except Exception:
        pass
    return None


async def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    payload = decode_token(token)
    if not payload:
        oidc = await verify_oidc_token(token)
        if oidc:
            payload = {"sub": oidc.get("preferred_username"), "email": oidc.get("email")}
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    username = payload.get("sub")
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token claims")

    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()

    if not user:
        try:
            user = User(
                username=username,
                email=payload.get("email", f"{username}@unknown"),
                role="viewer",
                is_active=True,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
        except Exception:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User provisioning failed")

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User inactive")

    request.state.user = user
    return user


ROLE_HIERARCHY = {"auditor": 1, "viewer": 2, "operator": 3, "admin": 4}


def require_role(*allowed_roles: str) -> Callable:
    async def dependency(user: User = Depends(get_current_user)) -> User:
        user_level = ROLE_HIERARCHY.get(user.role, 0)
        required_level = min(ROLE_HIERARCHY.get(r, 99) for r in allowed_roles)
        if user_level < required_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' insufficient. Required: one of {allowed_roles}",
            )
        return user
    return dependency


require_viewer = require_role("viewer")
require_operator = require_role("operator")
require_admin = require_role("admin")
require_auditor = require_role("auditor")


async def log_action(
    db: AsyncSession, user: User, action: str,
    resource_type: str | None = None, resource_id: str | None = None,
    details: dict | None = None, ip_address: str | None = None,
) -> None:
    try:
        entry = AuditLog(
            user_id=user.id, action=action,
            resource_type=resource_type, resource_id=resource_id,
            details=details or {}, ip_address=ip_address,
        )
        db.add(entry)
        await db.commit()
    except Exception:
        await db.rollback()


async def seed_default_users(db: AsyncSession) -> None:
    defaults = [
        (settings.default_admin_user, "admin@iac.local", settings.default_admin_password, "admin"),
        (settings.default_viewer_user, "viewer@iac.local", settings.default_viewer_password, "viewer"),
        ("operator", "operator@iac.local", "operator", "operator"),
        ("auditor", "auditor@iac.local", "auditor", "auditor"),
    ]
    try:
        for username, email, password, role in defaults:
            result = await db.execute(select(User).where(User.username == username))
            if not result.scalar_one_or_none():
                user = User(
                    username=username, email=email,
                    hashed_password=hash_password(password),
                    role=role, is_active=True,
                )
                db.add(user)
        await db.commit()
    except Exception:
        await db.rollback()
