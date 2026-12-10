"""Phase 4 Stage 4-2: Centre-bound LAN device enrolment and active-exam admin host controls."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    AssignmentRelease,
    AssignmentStatus,
    CandidateSession,
    CentreDevice,
    CentreExamAssignment,
    ExamCentre,
    ReleaseStatus,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import auth_code
from app.security.audit import record_audit_event
from app.services.exceptions import InvalidStateError, NotFoundError


def compute_device_token_hmac(raw_token: str) -> str:
    """Compute HMAC-SHA256 digest of a device enrolment token (never stored in plaintext)."""
    settings = get_settings()
    key = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    return hmac.new(key, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def enrol_centre_device(
    db: Session,
    *,
    centre_public_id: str,
    device_label: str,
    actor: User,
) -> tuple[CentreDevice, str]:
    """Enrol a candidate workstation for a specific active centre and return the token once."""
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Examination centre not found")
    if not centre.is_active:
        raise InvalidStateError("Cannot enrol devices for an inactive examination centre")

    raw_token = f"DEV1_{secrets.token_urlsafe(32)}"
    token_prefix = raw_token[:12]
    token_hmac = compute_device_token_hmac(raw_token)
    now = utc_now()

    device = CentreDevice(
        public_id=new_uuid(),
        centre_id=centre.id,
        device_label=device_label,
        token_prefix=token_prefix,
        token_hmac=token_hmac,
        is_active=True,
        registered_by=actor.id,
        created_at=now,
    )
    db.add(device)
    db.flush()

    record_audit_event(
        db,
        event_type="DEVICE_ENROLLED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE_DEVICE",
        target_ref=device.public_id,
        details={
            "centre_code": centre.centre_code,
            "centre_public_id": centre.public_id,
            "device_label": device_label,
            "token_prefix": token_prefix,
        },
    )
    db.commit()
    db.refresh(device)
    return device, raw_token


def list_centre_devices(db: Session, *, centre_public_id: str) -> list[CentreDevice]:
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Examination centre not found")
    return list(
        db.scalars(
            select(CentreDevice)
            .where(CentreDevice.centre_id == centre.id)
            .order_by(CentreDevice.created_at.desc(), CentreDevice.id.desc())
        ).all()
    )


def revoke_centre_device(
    db: Session,
    *,
    centre_public_id: str,
    device_public_id: str,
    reason: str,
    actor: User,
) -> CentreDevice:
    """Revoke an enrolled workstation and terminate any active CBT sessions bound to it."""
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Examination centre not found")

    device = db.scalar(
        select(CentreDevice).where(
            CentreDevice.public_id == device_public_id,
            CentreDevice.centre_id == centre.id,
        )
    )
    if device is None:
        raise NotFoundError("Enrolled device not found for this centre")
    if not device.is_active:
        raise InvalidStateError("Device is already revoked")

    now = utc_now()
    device.is_active = False
    device.revoked_by = actor.id
    device.revoked_at = now
    device.revoke_reason = reason

    active_sessions = list(
        db.scalars(
            select(CandidateSession).where(
                CandidateSession.device_id == device.id,
                CandidateSession.is_active.is_(True),
            )
        ).all()
    )
    for sess in active_sessions:
        sess.is_active = False
        sess.invalidated_at = now
        sess.invalidated_reason = "Bound terminal device revoked"

    record_audit_event(
        db,
        event_type="DEVICE_REVOKED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE_DEVICE",
        target_ref=device.public_id,
        details={
            "centre_code": centre.centre_code,
            "device_label": device.device_label,
            "reason": reason,
            "invalidated_sessions": len(active_sessions),
        },
    )
    db.commit()
    db.refresh(device)
    return device


def verify_centre_device_token(
    db: Session,
    *,
    centre_id: int,
    raw_token: str | None,
) -> CentreDevice | None:
    """Validate raw device token against active devices bound strictly to centre_id."""
    if not raw_token or len(raw_token.strip()) < 16:
        return None
    candidate_hmac = compute_device_token_hmac(raw_token.strip())
    device = db.scalar(
        select(CentreDevice).where(CentreDevice.token_hmac == candidate_hmac)
    )
    if device is None or not device.is_active or device.centre_id != centre_id:
        return None
    if not hmac.compare_digest(device.token_hmac, candidate_hmac):
        return None
    device.last_seen_at = utc_now()
    return device


def has_active_exam_window(db: Session) -> bool:
    """Return True if any assignment is ACTIVE or currently holds an unlocked DECRYPTED release."""
    active_assignment = db.scalar(
        select(CentreExamAssignment.id)
        .where(CentreExamAssignment.status == AssignmentStatus.ACTIVE)
        .limit(1)
    )
    if active_assignment is not None:
        return True
    active_release = db.scalar(
        select(AssignmentRelease.id)
        .where(AssignmentRelease.status == ReleaseStatus.DECRYPTED)
        .limit(1)
    )
    return active_release is not None


def is_host_allowed_for_admin(client_host: str | None, allowed_entries: tuple[str, ...]) -> bool:
    """Check client IP/hostname against configured allowlist (exact strings or CIDR networks)."""
    if not client_host:
        return False
    cleaned = client_host.strip()
    if cleaned in allowed_entries:
        return True
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    for entry in allowed_entries:
        if "/" in entry:
            try:
                if ip_obj in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        else:
            try:
                if ip_obj == ipaddress.ip_address(entry):
                    return True
            except ValueError:
                continue
    return False
