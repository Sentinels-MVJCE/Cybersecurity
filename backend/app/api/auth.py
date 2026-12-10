"""Authentication routes (login, logout, password change, current user) with session tracking."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import (
    TokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.core.config import get_settings
from app.core.db import get_db
from app.core.permissions import (
    get_current_user,
    resolve_client_ip,
    resolve_device_fingerprint,
)
from app.models import AdminEditToken, User, UserSession
from app.models.entities import new_uuid, utc_now
from app.schemas.auth import ChangePasswordRequest, LoginRequest, UserPublic
from app.security.audit import record_audit_event

router = APIRouter(tags=["auth"])


def _revoke_session_and_edit_tokens(
    db: Session, *, session_id: str, reason: str
) -> None:
    now = utc_now()
    sess = db.scalar(select(UserSession).where(UserSession.public_id == session_id))
    if sess is not None and sess.is_active:
        sess.is_active = False
        sess.revoked_at = now
        sess.revoke_reason = reason
    tokens = list(
        db.scalars(
            select(AdminEditToken).where(
                AdminEditToken.session_id == session_id,
                AdminEditToken.revoked_at.is_(None),
            )
        ).all()
    )
    for tok in tokens:
        tok.revoked_at = now
        tok.revoke_reason = reason


def revoke_all_user_sessions_and_edit_tokens(
    db: Session, *, user_id: int, reason: str
) -> None:
    """Revoke every active session and short-lived admin edit token for a user."""
    now = utc_now()
    sessions = list(
        db.scalars(
            select(UserSession).where(
                UserSession.user_id == user_id,
                UserSession.is_active.is_(True),
            )
        ).all()
    )
    for sess in sessions:
        sess.is_active = False
        sess.revoked_at = now
        sess.revoke_reason = reason

    tokens = list(
        db.scalars(
            select(AdminEditToken).where(
                AdminEditToken.user_id == user_id,
                AdminEditToken.revoked_at.is_(None),
            )
        ).all()
    )
    for tok in tokens:
        tok.revoked_at = now
        tok.revoke_reason = reason


@router.post("/api/auth/login", response_model=UserPublic)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> UserPublic:
    settings = get_settings()
    user = db.scalar(select(User).where(User.username == payload.username.strip()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is deactivated",
        )

    source_ip = resolve_client_ip(request, settings)
    device_fp = resolve_device_fingerprint(request)
    now = utc_now()
    user_sess = UserSession(
        public_id=new_uuid(),
        user_id=user.id,
        role=user.role,
        source_ip=source_ip,
        device_fingerprint=device_fp,
        is_active=True,
        created_at=now,
        last_seen_at=now,
    )
    db.add(user_sess)
    db.commit()

    token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role.value,
        settings=settings,
        session_id=user_sess.public_id,
    )
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    return UserPublic.model_validate(user)


@router.post("/api/auth/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    settings = get_settings()
    raw_token = request.cookies.get(settings.cookie_name)
    if raw_token:
        try:
            payload = decode_access_token(raw_token, settings)
            if payload.session_id:
                _revoke_session_and_edit_tokens(
                    db, session_id=payload.session_id, reason="logout"
                )
                db.commit()
        except TokenError:
            pass
    response.delete_cookie(
        key=settings.cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    return {"message": "Logged out"}


@router.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Rotate user password and immediately revoke all sessions and admin edit tokens."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="New password must differ from current password",
        )

    settings = get_settings()
    current_user.password_hash = hash_password(payload.new_password)
    revoke_all_user_sessions_and_edit_tokens(
        db, user_id=current_user.id, reason="password_change"
    )
    record_audit_event(
        db,
        event_type="PASSWORD_CHANGED",
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        target_type="USER",
        target_ref=current_user.username,
        details={"revoked_all_sessions": True},
    )
    db.commit()

    response.delete_cookie(
        key=settings.cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    return {"message": "Password changed; please log in again"}


@router.get("/api/me", response_model=UserPublic)
def get_me(current_user: User = Depends(get_current_user)) -> UserPublic:
    return UserPublic.model_validate(current_user)
