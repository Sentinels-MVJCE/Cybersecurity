"""FastAPI authentication, RBAC, and custodian separation dependencies."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import TokenError, decode_access_token
from app.core.config import get_settings
from app.core.db import get_db
from app.models import KeyCustodian, User, UserRole


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """Authenticate caller from the httpOnly JWT cookie and verify active account."""
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    try:
        payload = decode_access_token(token, settings)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc

    user = db.get(User, payload.user_id)
    if user is None or user.role.value != payload.role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication session",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is deactivated",
        )
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Build a FastAPI dependency enforcing that the user has an allowed role."""

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return _dependency


require_admin = require_roles(UserRole.ADMIN)
require_setter = require_roles(UserRole.SETTER)
require_authenticated = require_roles(UserRole.SETTER, UserRole.ADMIN)


def require_key_custodian(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> tuple[User, KeyCustodian]:
    """Enforce explicit custodian authorization for sensitive key-release operations."""
    custodian = db.scalar(
        select(KeyCustodian).where(
            KeyCustodian.user_id == current_admin.id,
            KeyCustodian.is_active.is_(True),
        )
    )
    if custodian is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authenticated administrator is not an authorized key custodian",
        )
    return current_admin, custodian
