"""FastAPI authentication, RBAC, and custodian separation dependencies."""

from __future__ import annotations

from collections.abc import Callable

import hmac
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.auth import TokenError, decode_access_token
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.models import (
    CandidateSession,
    ExamCandidate,
    KeyCustodian,
    User,
    UserRole,
    UserSession,
)


@dataclass(frozen=True)
class SessionContext:
    """Server-observed attribution context for the current authenticated request."""

    session_id: str | None
    source_ip: str
    device_fingerprint: str | None


def resolve_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Resolve client IP from server-side socket, honoring X-Forwarded-For only if trusted."""
    cfg = settings or get_settings()
    if cfg.trust_proxy_headers:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


def resolve_device_fingerprint(request: Request) -> str | None:
    """Extract client-supplied device fingerprint hint (spoofable, hint only)."""
    raw = (
        request.headers.get("x-client-fingerprint")
        or request.headers.get("x-device-fingerprint")
        or ""
    ).strip()
    if not raw:
        return None
    return raw[:255]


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
    if payload.session_id:
        user_sess = db.scalar(
            select(UserSession).where(
                UserSession.public_id == payload.session_id,
                UserSession.user_id == user.id,
            )
        )
        if user_sess is None or not user_sess.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication session has been revoked",
            )
        user_sess.last_seen_at = datetime.now(timezone.utc).replace(microsecond=0)

    request.state.session_id = payload.session_id
    request.state.source_ip = resolve_client_ip(request, settings)
    request.state.device_fingerprint = resolve_device_fingerprint(request)
    return user


def get_session_context(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> SessionContext:
    """Return attribution context populated by `get_current_user`."""
    _ = current_user
    settings = get_settings()
    return SessionContext(
        session_id=getattr(request.state, "session_id", None),
        source_ip=getattr(request.state, "source_ip", None)
        or resolve_client_ip(request, settings),
        device_fingerprint=getattr(request.state, "device_fingerprint", None)
        or resolve_device_fingerprint(request),
    )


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


def require_admin(
    request: Request,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> User:
    """Enforce ADMIN role plus active-exam allowed-host restriction when enabled."""
    settings = get_settings()
    if settings.restrict_admin_during_exam:
        from app.security.audit import record_audit_event
        from app.services import device_service

        if device_service.has_active_exam_window(db):
            client_host = request.client.host if request.client else ""
            if not device_service.is_host_allowed_for_admin(
                client_host, settings.admin_allowed_hosts
            ):
                record_audit_event(
                    db,
                    event_type="ADMIN_HOST_BLOCKED",
                    actor_user_id=current_user.id,
                    actor_username=current_user.username,
                    target_type="ADMIN_ROUTE",
                    target_ref=request.url.path,
                    details={"client_host": client_host or "unknown"},
                    commit=True,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Admin routes are restricted during an active exam window to authorized hosts",
                )
    return current_user


require_setter = require_roles(UserRole.SETTER)
require_authenticated = require_roles(UserRole.SETTER, UserRole.ADMIN)


def require_admin_deny_candidate(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """Enforce ADMIN role while explicitly returning 403 for authenticated candidates (vs 401 anon)."""
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if not token:
        cand_cookie = request.cookies.get(settings.candidate_cookie_name)
        if cand_cookie:
            from app.services.cbt_service import compute_session_token_hmac

            tok_hmac = compute_session_token_hmac(cand_cookie)
            cand_sess = db.scalar(
                select(CandidateSession).where(
                    CandidateSession.session_token_hmac == tok_hmac,
                    CandidateSession.is_active.is_(True),
                )
            )
            now = datetime.now(timezone.utc)
            if cand_sess is not None and _as_utc(cand_sess.expires_at) > now:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Candidates are not permitted to perform admin actions",
                )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    user = get_current_user(request, db)
    if user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions",
        )
    return require_admin(request, user, db)


def session_context_from_request(request: Request) -> SessionContext:
    """Read SessionContext populated by `get_current_user` without adding a duplicate auth dependency."""
    settings = get_settings()
    return SessionContext(
        session_id=getattr(request.state, "session_id", None),
        source_ip=getattr(request.state, "source_ip", None)
        or resolve_client_ip(request, settings),
        device_fingerprint=getattr(request.state, "device_fingerprint", None)
        or resolve_device_fingerprint(request),
    )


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


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def get_current_candidate_session(
    request: Request,
    db: Session = Depends(get_db),
) -> tuple[ExamCandidate, CandidateSession]:
    """Authenticate an offline CBT candidate via httpOnly HMAC token + client fingerprint."""
    from app.services.cbt_service import (
        compute_client_fingerprint_hash,
        compute_session_token_hmac,
    )

    settings = get_settings()
    if settings.lan_strict_origin_check and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and origin not in settings.cors_origins:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin candidate request blocked by LAN origin policy",
            )

    raw_token = request.cookies.get(settings.candidate_cookie_name)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Candidate authentication required",
        )

    token_hmac = compute_session_token_hmac(raw_token)
    sess = db.scalar(
        select(CandidateSession)
        .options(
            joinedload(CandidateSession.candidate).joinedload(ExamCandidate.assignment),
            joinedload(CandidateSession.candidate).joinedload(ExamCandidate.centre),
            joinedload(CandidateSession.candidate).joinedload(ExamCandidate.submission),
            joinedload(CandidateSession.device),
        )
        .where(CandidateSession.session_token_hmac == token_hmac)
    )
    if sess is None or not sess.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Candidate session is invalid or superseded by a newer login",
        )
    if sess.device_id is not None or settings.require_device_enrolment:
        from app.services import device_service

        if sess.device is None or not sess.device.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Enrolled workstation device is missing or revoked",
            )
        hdr_dev = request.headers.get("x-device-token")
        cookie_dev = request.cookies.get(settings.device_cookie_name)
        presented = hdr_dev or cookie_dev
        if not presented or not hmac.compare_digest(
            device_service.compute_device_token_hmac(presented.strip()),
            sess.device.token_hmac,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Workstation device token mismatch",
            )
    now = datetime.now(timezone.utc)
    if now > _as_utc(sess.expires_at):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Candidate session has expired",
        )

    fp_hash = compute_client_fingerprint_hash(
        request.headers.get("user-agent", ""),
        request.headers.get("x-client-fingerprint", ""),
    )
    if not hmac.compare_digest(sess.client_fingerprint_hash, fp_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Candidate session client fingerprint mismatch",
        )

    return sess.candidate, sess
