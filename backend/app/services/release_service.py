"""Phase 3C Centre Authorization, Strictly In-Memory Shamir 3-of-5 Release & Decryption Service."""

from __future__ import annotations

import hmac
import itertools
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models import (
    AssignmentRelease,
    AssignmentStatus,
    AttemptScopeType,
    AuthAttemptCounter,
    AuthCodeStatus,
    CentreAuthCode,
    CentreExamAssignment,
    ExamPackage,
    KeyCustodian,
    MasterKeyConfig,
    PackageDownload,
    PackageDownloadStatus,
    PackageStatus,
    ReleaseCustodianApproval,
    ReleaseStatus,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.assignments import ReleasePolicySchema
from app.security import auth_code, envelope, shamir
from app.security.audit import record_audit_event
from app.services.exceptions import (
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RateLimitError,
)
from app.services.package_container import parse_container
from app.services.package_verifier import verify_package_file
from app.services.readiness_service import _build_trusted_metadata, _trusted_keys_map
from app.services.release_memory import (
    ReleasedPaperHandle,
    _wipe_bytearray,
    released_paper_store,
    share_vault,
)
from app.services.storage_service import get_centre_store


@dataclass(frozen=True)
class ProvisionedAuthCodeResult:
    record: CentreAuthCode
    raw_authorization_code: str


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load_assignment_full(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str | None = None,
) -> CentreExamAssignment:
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
            joinedload(CentreExamAssignment.batch),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")
    if centre_public_id is not None and assignment.centre.public_id != centre_public_id:
        raise NotFoundError("Assignment does not belong to the specified centre")
    return assignment


def _load_release_full(db: Session, release_id: int) -> AssignmentRelease:
    return db.scalar(
        select(AssignmentRelease)
        .options(
            joinedload(AssignmentRelease.assignment),
            joinedload(AssignmentRelease.centre),
            joinedload(AssignmentRelease.exam_session),
            joinedload(AssignmentRelease.package),
            joinedload(AssignmentRelease.auth_code),
            joinedload(AssignmentRelease.initiator),
            joinedload(AssignmentRelease.revoker),
            joinedload(AssignmentRelease.approvals).joinedload(
                ReleaseCustodianApproval.user
            ),
        )
        .where(AssignmentRelease.id == release_id)
        .execution_options(populate_existing=True)
    )  # type: ignore[return-value]


def _expire_if_ttl_elapsed(db: Session, rel: AssignmentRelease) -> AssignmentRelease:
    now = utc_now()
    changed = False
    if rel.status == ReleaseStatus.DECRYPTED and rel.expires_at is not None:
        exp = _ensure_utc(rel.expires_at)
        handle = released_paper_store.get_handle(rel.public_id)
        if (exp is not None and now > exp) or (handle is None):
            released_paper_store.wipe_release(rel.public_id)
            rel.status = ReleaseStatus.EXPIRED
            rel.failure_reason = "Decrypted release handle TTL elapsed"
            rel.updated_at = now
            record_audit_event(
                db,
                event_type="RELEASE_EXPIRED",
                actor_user_id=None,
                actor_username="system",
                target_type="RELEASE",
                target_ref=rel.public_id,
                details={"assignment_public_id": rel.assignment.public_id},
            )
            changed = True
    if changed:
        db.commit()
    return rel


def _get_release_by_public_id(
    db: Session,
    *,
    release_public_id: str,
    assignment_public_id: str | None = None,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    rel_id = db.scalar(
        select(AssignmentRelease.id).where(
            AssignmentRelease.public_id == release_public_id
        )
    )
    if rel_id is None:
        raise NotFoundError("Assignment release record not found")
    rel = _load_release_full(db, rel_id)
    if assignment_public_id is not None and rel.assignment.public_id != assignment_public_id:
        raise NotFoundError("Release does not belong to the specified assignment")
    if centre_public_id is not None and rel.centre.public_id != centre_public_id:
        raise NotFoundError("Release does not belong to the specified centre")
    return _expire_if_ttl_elapsed(db, rel)


def get_release_by_assignment(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    assignment = _load_assignment_full(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    rel_id = db.scalar(
        select(AssignmentRelease.id).where(
            AssignmentRelease.assignment_id == assignment.id
        )
    )
    if rel_id is None:
        raise NotFoundError("No release has been initiated for this assignment")
    return _expire_if_ttl_elapsed(db, _load_release_full(db, rel_id))


def list_releases(
    db: Session,
    *,
    centre_public_id: str | None = None,
    assignment_public_id: str | None = None,
) -> list[AssignmentRelease]:
    stmt = (
        select(AssignmentRelease)
        .options(
            joinedload(AssignmentRelease.assignment),
            joinedload(AssignmentRelease.centre),
            joinedload(AssignmentRelease.exam_session),
            joinedload(AssignmentRelease.package),
            joinedload(AssignmentRelease.auth_code),
            joinedload(AssignmentRelease.initiator),
            joinedload(AssignmentRelease.revoker),
            joinedload(AssignmentRelease.approvals).joinedload(
                ReleaseCustodianApproval.user
            ),
        )
        .order_by(AssignmentRelease.updated_at.desc(), AssignmentRelease.id.desc())
    )
    releases = list(db.scalars(stmt).unique().all())
    if centre_public_id:
        releases = [r for r in releases if r.centre.public_id == centre_public_id]
    if assignment_public_id:
        releases = [r for r in releases if r.assignment.public_id == assignment_public_id]
    return releases


def _load_auth_code_full(db: Session, code_id: int) -> CentreAuthCode:
    return db.scalar(
        select(CentreAuthCode)
        .options(
            joinedload(CentreAuthCode.centre),
            joinedload(CentreAuthCode.exam_session),
            joinedload(CentreAuthCode.assignment),
            joinedload(CentreAuthCode.package),
            joinedload(CentreAuthCode.creator),
            joinedload(CentreAuthCode.user_used_by),
            joinedload(CentreAuthCode.revoker),
        )
        .where(CentreAuthCode.id == code_id)
        .execution_options(populate_existing=True)
    )  # type: ignore[return-value]


def list_auth_codes(
    db: Session,
    *,
    assignment_public_id: str | None = None,
    centre_public_id: str | None = None,
) -> list[CentreAuthCode]:
    rows = list(
        db.scalars(
            select(CentreAuthCode)
            .options(
                joinedload(CentreAuthCode.centre),
                joinedload(CentreAuthCode.exam_session),
                joinedload(CentreAuthCode.assignment),
                joinedload(CentreAuthCode.package),
                joinedload(CentreAuthCode.creator),
                joinedload(CentreAuthCode.user_used_by),
                joinedload(CentreAuthCode.revoker),
            )
            .order_by(CentreAuthCode.created_at.desc(), CentreAuthCode.id.desc())
        )
        .unique()
        .all()
    )
    if assignment_public_id:
        rows = [c for c in rows if c.assignment.public_id == assignment_public_id]
    if centre_public_id:
        rows = [c for c in rows if c.centre.public_id == centre_public_id]
    return rows


def _get_current_eligible_package(
    db: Session, *, assignment: CentreExamAssignment
) -> ExamPackage:
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.exam_session),
            joinedload(ExamPackage.assignment),
            joinedload(ExamPackage.paper),
            joinedload(ExamPackage.batch),
        )
        .where(
            ExamPackage.assignment_id == assignment.id,
            ExamPackage.is_current.is_(True),
        )
    )
    if pkg is None:
        raise InvalidStateError("No current encrypted SEP3B package exists for this assignment")
    if pkg.status in {PackageStatus.REVOKED, PackageStatus.SUPERSEDED, PackageStatus.FAILED}:
        raise InvalidStateError(
            f"Current package is {pkg.status.value} and cannot be authorized for release"
        )
    if pkg.status == PackageStatus.GENERATING:
        raise InvalidStateError("Package generation is still in progress")
    return pkg


def provision_centre_auth_code(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str,
    actor: User,
    ttl_seconds: int | None = None,
) -> ProvisionedAuthCodeResult:
    """Provision a bound V1 Base32 authorization code (returning the raw code once; storing HMAC only)."""
    settings = get_settings()
    assignment = _load_assignment_full(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    if not assignment.centre.is_active:
        raise InvalidStateError("Inactive exam centres cannot receive authorization codes")
    if assignment.status not in {AssignmentStatus.SCHEDULED, AssignmentStatus.ACTIVE}:
        raise InvalidStateError(
            f"Assignment must be SCHEDULED or ACTIVE to issue an authorization code (current: {assignment.status.value})"
        )

    pkg = _get_current_eligible_package(db, assignment=assignment)
    existing_release = db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.assignment_id == assignment.id)
    )
    if existing_release is not None and existing_release.status == ReleaseStatus.DECRYPTED:
        raise InvalidStateError("Paper is already decrypted; cannot provision a new code")

    now = utc_now()
    effective_ttl = ttl_seconds or settings.centre_auth_code_ttl_seconds
    expires_at = now + timedelta(seconds=effective_ttl)

    # Revoke any previously active unused codes for this assignment
    prior_active = list(
        db.scalars(
            select(CentreAuthCode).where(
                CentreAuthCode.assignment_id == assignment.id,
                CentreAuthCode.status == AuthCodeStatus.ACTIVE,
            )
        ).all()
    )
    for old_code in prior_active:
        old_code.status = AuthCodeStatus.REVOKED
        old_code.revoked_by = actor.id
        old_code.revoked_at = now
        old_code.revoke_reason = "Superseded by newly provisioned authorization code"
        record_audit_event(
            db,
            event_type="CENTRE_AUTH_CODE_REVOKED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="AUTH_CODE",
            target_ref=old_code.public_id,
            details={
                "assignment_public_id": assignment.public_id,
                "centre_code": assignment.centre.centre_code,
                "reason": "superseded_by_new_code",
            },
        )
    if prior_active:
        db.flush()

    raw_code, token_bytes = auth_code.generate_centre_auth_code()
    hmac_key = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    verifier_hmac = auth_code.compute_auth_code_verifier_hmac(
        hmac_key=hmac_key,
        token_bytes=token_bytes,
        centre_public_id=assignment.centre.public_id,
        session_public_id=assignment.exam_session.public_id,
        assignment_public_id=assignment.public_id,
        package_version=pkg.version,
    )
    del token_bytes

    rec = CentreAuthCode(
        public_id=new_uuid(),
        centre_id=assignment.centre.id,
        exam_session_id=assignment.exam_session.id,
        assignment_id=assignment.id,
        package_id=pkg.id,
        package_version=pkg.version,
        format_version=auth_code.CODE_VERSION,
        verifier_hmac=verifier_hmac,
        status=AuthCodeStatus.ACTIVE,
        expires_at=expires_at,
        created_by=actor.id,
        created_at=now,
    )
    db.add(rec)
    db.flush()

    record_audit_event(
        db,
        event_type="CENTRE_AUTH_CODE_PROVISIONED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="AUTH_CODE",
        target_ref=rec.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "session_public_id": assignment.exam_session.public_id,
            "package_public_id": pkg.public_id,
            "package_version": pkg.version,
            "expires_at": expires_at.isoformat(),
        },
    )
    db.commit()
    return ProvisionedAuthCodeResult(
        record=_load_auth_code_full(db, rec.id),
        raw_authorization_code=raw_code,
    )


def revoke_centre_auth_code(
    db: Session,
    *,
    code_public_id: str,
    reason: str,
    actor: User,
    centre_public_id: str | None = None,
) -> CentreAuthCode:
    code_id = db.scalar(
        select(CentreAuthCode.id).where(CentreAuthCode.public_id == code_public_id)
    )
    if code_id is None:
        raise NotFoundError("Centre authorization code not found")
    code = _load_auth_code_full(db, code_id)
    if centre_public_id is not None and code.centre.public_id != centre_public_id:
        raise NotFoundError("Authorization code does not belong to the specified centre")
    if code.status == AuthCodeStatus.REVOKED:
        raise InvalidStateError("Authorization code is already revoked")

    now = utc_now()
    code.status = AuthCodeStatus.REVOKED
    code.revoked_by = actor.id
    code.revoked_at = now
    code.revoke_reason = reason

    record_audit_event(
        db,
        event_type="CENTRE_AUTH_CODE_REVOKED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="AUTH_CODE",
        target_ref=code.public_id,
        details={
            "assignment_public_id": code.assignment.public_id,
            "centre_code": code.centre.centre_code,
            "reason": reason,
        },
    )

    # If a release is bound to this code and active/pending/decrypted, abort and wipe memory
    rel = db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.auth_code_id == code.id)
    )
    if rel is not None and rel.status in {
        ReleaseStatus.PENDING,
        ReleaseStatus.VERIFYING,
        ReleaseStatus.AUTHORIZED,
        ReleaseStatus.DECRYPTED,
    }:
        rel.status = ReleaseStatus.REVOKED
        rel.revoked_by = actor.id
        rel.revoked_at = now
        rel.revoke_reason = f"Authorization code revoked: {reason}"
        share_vault.wipe_session(rel.public_id)
        released_paper_store.wipe_release(rel.public_id)
        record_audit_event(
            db,
            event_type="RELEASE_REVOKED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=rel.public_id,
            details={
                "assignment_public_id": code.assignment.public_id,
                "centre_code": code.centre.centre_code,
                "reason": rel.revoke_reason,
            },
        )

    db.commit()
    return _load_auth_code_full(db, code.id)


def _attempt_scopes(
    *, assignment_public_id: str, username: str, client_ip: str
) -> list[tuple[AttemptScopeType, str]]:
    return [
        (AttemptScopeType.ASSIGNMENT, assignment_public_id),
        (AttemptScopeType.USER, username),
        (AttemptScopeType.CLIENT_IP, client_ip or "unknown"),
    ]


def _enforce_rate_limits(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
    client_ip: str,
    now: datetime,
) -> None:
    scopes = _attempt_scopes(
        assignment_public_id=assignment_public_id,
        username=actor.username,
        client_ip=client_ip,
    )
    for scope_type, scope_key in scopes:
        counter = db.scalar(
            select(AuthAttemptCounter).where(
                AuthAttemptCounter.scope_type == scope_type,
                AuthAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            continue
        locked_until = _ensure_utc(counter.locked_until)
        backoff_until = _ensure_utc(counter.backoff_until)
        if locked_until and locked_until > now:
            wait_sec = int((locked_until - now).total_seconds()) + 1
            record_audit_event(
                db,
                event_type="AUTH_ATTEMPT_BLOCKED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="ASSIGNMENT",
                target_ref=assignment_public_id,
                details={
                    "reason": "LOCKOUT_ACTIVE",
                    "scope_type": scope_type.value,
                    "retry_after_seconds": wait_sec,
                },
                commit=True,
            )
            raise RateLimitError(
                "Too many failed authorization attempts; retry after lockout expires",
                retry_after_seconds=wait_sec,
            )
        if backoff_until and backoff_until > now:
            wait_sec = int((backoff_until - now).total_seconds()) + 1
            record_audit_event(
                db,
                event_type="AUTH_ATTEMPT_BLOCKED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="ASSIGNMENT",
                target_ref=assignment_public_id,
                details={
                    "reason": "BACKOFF_ACTIVE",
                    "scope_type": scope_type.value,
                    "retry_after_seconds": wait_sec,
                },
                commit=True,
            )
            raise RateLimitError(
                "Authorization attempt throttled; wait for backoff window",
                retry_after_seconds=wait_sec,
            )


def _record_failed_auth_attempt(
    db: Session,
    *,
    assignment_public_id: str,
    centre_code: str,
    actor: User,
    client_ip: str,
    reason_code: str,
    now: datetime,
) -> None:
    settings = get_settings()
    scopes = _attempt_scopes(
        assignment_public_id=assignment_public_id,
        username=actor.username,
        client_ip=client_ip,
    )
    lockout_triggered = False
    max_count_seen = 0
    for scope_type, scope_key in scopes:
        counter = db.scalar(
            select(AuthAttemptCounter).where(
                AuthAttemptCounter.scope_type == scope_type,
                AuthAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            counter = AuthAttemptCounter(
                scope_type=scope_type,
                scope_key=scope_key,
                attempt_count=1,
                first_attempt_at=now,
                last_attempt_at=now,
            )
            db.add(counter)
        else:
            locked_until = _ensure_utc(counter.locked_until)
            if locked_until and locked_until <= now:
                counter.attempt_count = 1
                counter.first_attempt_at = now
                counter.locked_until = None
            else:
                counter.attempt_count += 1
            counter.last_attempt_at = now

        max_count_seen = max(max_count_seen, counter.attempt_count)
        backoff_sec = settings.auth_backoff_base_seconds * (
            2 ** min(max(counter.attempt_count - 1, 0), 6)
        )
        counter.backoff_until = now + timedelta(seconds=backoff_sec)
        if counter.attempt_count >= settings.auth_max_attempts:
            counter.locked_until = now + timedelta(seconds=settings.auth_lockout_seconds)
            lockout_triggered = True

    record_audit_event(
        db,
        event_type="CENTRE_AUTH_CODE_FAILED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ASSIGNMENT",
        target_ref=assignment_public_id,
        details={
            "centre_code": centre_code,
            "reason_code": reason_code,
            "attempt_count": max_count_seen,
            "client_ip": client_ip or "unknown",
        },
    )
    if lockout_triggered:
        record_audit_event(
            db,
            event_type="CENTRE_AUTH_LOCKOUT_TRIGGERED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment_public_id,
            details={
                "centre_code": centre_code,
                "lockout_seconds": settings.auth_lockout_seconds,
                "attempt_count": max_count_seen,
            },
        )
    db.commit()


def _clear_attempt_counters(
    db: Session,
    *,
    assignment_public_id: str,
    username: str,
    client_ip: str,
) -> None:
    scopes = _attempt_scopes(
        assignment_public_id=assignment_public_id,
        username=username,
        client_ip=client_ip,
    )
    for scope_type, scope_key in scopes:
        db.execute(
            delete(AuthAttemptCounter).where(
                AuthAttemptCounter.scope_type == scope_type,
                AuthAttemptCounter.scope_key == scope_key,
            )
        )


def _parse_release_policy(assignment: CentreExamAssignment) -> ReleasePolicySchema:
    if not assignment.release_policy_json:
        return ReleasePolicySchema()
    try:
        return ReleasePolicySchema.model_validate(
            json.loads(assignment.release_policy_json)
        )
    except Exception:
        return ReleasePolicySchema()


def _validate_exam_window(
    db: Session,
    *,
    assignment: CentreExamAssignment,
    actor: User,
    now: datetime,
) -> ReleasePolicySchema:
    settings = get_settings()
    if not assignment.centre.is_active:
        raise InvalidStateError("Exam centre is inactive")
    if assignment.status not in {AssignmentStatus.SCHEDULED, AssignmentStatus.ACTIVE}:
        raise InvalidStateError(
            f"Assignment status '{assignment.status.value}' is not eligible for paper release"
        )

    policy = _parse_release_policy(assignment)
    early_minutes = policy.early_unlock_minutes or 0
    drift = timedelta(seconds=max(0, settings.release_clock_drift_seconds))
    start_utc = _ensure_utc(assignment.exam_session.start_utc)
    end_utc = _ensure_utc(assignment.exam_session.end_utc)
    assert start_utc is not None and end_utc is not None

    earliest_allowed = start_utc - timedelta(minutes=early_minutes) - drift
    latest_allowed = end_utc + drift

    if now < earliest_allowed:
        record_audit_event(
            db,
            event_type="RELEASE_WINDOW_DENIED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            details={
                "reason": "BEFORE_EARLY_UNLOCK_WINDOW",
                "centre_code": assignment.centre.centre_code,
                "early_unlock_minutes": early_minutes,
            },
            commit=True,
        )
        raise InvalidStateError(
            "Release denied: before the permitted scheduled early-unlock window"
        )
    if now > latest_allowed:
        record_audit_event(
            db,
            event_type="RELEASE_WINDOW_DENIED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            details={
                "reason": "AFTER_EXAM_WINDOW",
                "centre_code": assignment.centre.centre_code,
            },
            commit=True,
        )
        raise InvalidStateError(
            "Release denied: scheduled examination window has closed"
        )
    return policy


def validate_auth_code_for_release(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str,
    authorization_code: str,
    actor: User,
    client_ip: str = "127.0.0.1",
) -> AssignmentRelease:
    """Validate centre authorization code, enforce lockout & window policy, and initialize in-memory share collection."""
    settings = get_settings()
    now = utc_now()

    _enforce_rate_limits(
        db,
        assignment_public_id=assignment_public_id,
        actor=actor,
        client_ip=client_ip,
        now=now,
    )

    assignment = _load_assignment_full(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )

    existing_release = db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.assignment_id == assignment.id)
    )
    if existing_release is not None:
        if existing_release.status == ReleaseStatus.DECRYPTED:
            raise InvalidStateError(
                "Paper release has already been decrypted for this assignment; repeat release is rejected"
            )
        if existing_release.status in {
            ReleaseStatus.FAILED,
            ReleaseStatus.INTERRUPTED,
            ReleaseStatus.REVOKED,
            ReleaseStatus.EXPIRED,
        }:
            raise InvalidStateError(
                f"Release is in state {existing_release.status.value}; explicit admin re-arm is required"
            )
        if existing_release.code_verified_at is not None:
            raise InvalidStateError(
                "An authorization code has already been validated for this release"
            )

    _validate_exam_window(db, assignment=assignment, actor=actor, now=now)
    pkg = _get_current_eligible_package(db, assignment=assignment)

    try:
        parsed_code = auth_code.parse_centre_auth_code(authorization_code)
    except auth_code.AuthCodeFormatError:
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="MALFORMED_OR_CHECKSUM",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    hmac_key = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    candidate_hmac = auth_code.compute_auth_code_verifier_hmac(
        hmac_key=hmac_key,
        token_bytes=parsed_code.token_bytes,
        centre_public_id=assignment.centre.public_id,
        session_public_id=assignment.exam_session.public_id,
        assignment_public_id=assignment.public_id,
        package_version=pkg.version,
    )

    matched_code = db.scalar(
        select(CentreAuthCode).where(CentreAuthCode.verifier_hmac == candidate_hmac)
    )
    if matched_code is None:
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="BINDING_OR_CODE_MISMATCH",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    if (
        matched_code.assignment_id != assignment.id
        or matched_code.centre_id != assignment.centre.id
        or matched_code.exam_session_id != assignment.exam_session.id
        or matched_code.package_version != pkg.version
    ):
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="TARGET_BINDING_MISMATCH",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    if matched_code.status == AuthCodeStatus.USED:
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="CODE_REPLAYED",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    if matched_code.status == AuthCodeStatus.REVOKED:
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="CODE_REVOKED",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    expires_at = _ensure_utc(matched_code.expires_at)
    assert expires_at is not None
    if matched_code.status == AuthCodeStatus.EXPIRED or now > expires_at:
        matched_code.status = AuthCodeStatus.EXPIRED
        _record_failed_auth_attempt(
            db,
            assignment_public_id=assignment.public_id,
            centre_code=assignment.centre.centre_code,
            actor=actor,
            client_ip=client_ip,
            reason_code="CODE_EXPIRED",
            now=now,
        )
        raise ForbiddenError("Authorization code validation failed")

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    threshold = master_cfg.threshold if master_cfg else 3

    matched_code.status = AuthCodeStatus.USED
    matched_code.used_at = now
    matched_code.used_by = actor.id
    _clear_attempt_counters(
        db,
        assignment_public_id=assignment.public_id,
        username=actor.username,
        client_ip=client_ip,
    )

    if existing_release is None:
        release = AssignmentRelease(
            public_id=new_uuid(),
            assignment_id=assignment.id,
            centre_id=assignment.centre.id,
            exam_session_id=assignment.exam_session.id,
            package_id=pkg.id,
            auth_code_id=matched_code.id,
            status=ReleaseStatus.PENDING,
            required_threshold=threshold,
            initiated_by=actor.id,
            initiated_at=now,
            code_verified_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(release)
    else:
        release = existing_release
        release.package_id = pkg.id
        release.auth_code_id = matched_code.id
        release.status = ReleaseStatus.PENDING
        release.required_threshold = threshold
        release.initiated_by = actor.id
        release.initiated_at = now
        release.code_verified_at = now
        release.failure_reason = None
        release.revoke_reason = None
        release.updated_at = now

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise InvalidStateError("Concurrent release initialization conflict") from exc

    share_vault.create_or_reset(
        release_public_id=release.public_id,
        assignment_public_id=assignment.public_id,
        ttl_seconds=settings.release_share_session_ttl_seconds,
    )

    try:
        record_audit_event(
            db,
            event_type="CENTRE_AUTH_CODE_VERIFIED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "assignment_public_id": assignment.public_id,
                "centre_code": assignment.centre.centre_code,
                "auth_code_public_id": matched_code.public_id,
                "package_public_id": pkg.public_id,
                "package_version": pkg.version,
            },
        )
        db.commit()
    except Exception:
        share_vault.wipe_session(release.public_id)
        db.rollback()
        raise

    return _load_release_full(db, release.id)


def submit_custodian_share(
    db: Session,
    *,
    release_public_id: str,
    custodian_user: User,
    custodian: KeyCustodian,
    share_token: str,
    assignment_public_id: str | None = None,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    """Validate and buffer an authenticated custodian's Shamir share strictly in memory."""
    settings = get_settings()
    release = _get_release_by_public_id(
        db,
        release_public_id=release_public_id,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    now = utc_now()

    if release.status in {
        ReleaseStatus.DECRYPTED,
        ReleaseStatus.REVOKED,
        ReleaseStatus.FAILED,
        ReleaseStatus.INTERRUPTED,
        ReleaseStatus.EXPIRED,
    }:
        raise InvalidStateError(
            f"Cannot submit custodian share when release is {release.status.value}"
        )
    if release.status == ReleaseStatus.AUTHORIZED:
        raise InvalidStateError("Custodian threshold has already been reached for this release")
    if release.code_verified_at is None:
        raise InvalidStateError("Centre authorization code must be validated before custodian approvals")

    if settings.require_separate_release_initiator and release.initiated_by == custodian_user.id:
        record_audit_event(
            db,
            event_type="RELEASE_CUSTODIAN_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={"reason": "INITIATOR_CANNOT_BE_CUSTODIAN"},
            commit=True,
        )
        raise ForbiddenError("Release initiator cannot act as a custodian under current policy")

    if not share_vault.is_active_and_unexpired(release.public_id):
        release.status = ReleaseStatus.EXPIRED
        release.failure_reason = "In-memory custodian share session expired or lost after restart"
        release.updated_at = now
        share_vault.wipe_session(release.public_id)
        record_audit_event(
            db,
            event_type="RELEASE_SHARE_SESSION_EXPIRED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={"assignment_public_id": release.assignment.public_id},
        )
        db.commit()
        raise InvalidStateError("Custodian share session expired; re-arm and validate a fresh code")

    # Duplicate custodian or share index check in DB
    existing_cust = db.scalar(
        select(ReleaseCustodianApproval.id).where(
            ReleaseCustodianApproval.release_id == release.id,
            ReleaseCustodianApproval.custodian_id == custodian.id,
        )
    )
    if existing_cust is not None:
        record_audit_event(
            db,
            event_type="RELEASE_CUSTODIAN_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={"reason": "DUPLICATE_CUSTODIAN_SUBMISSION"},
            commit=True,
        )
        raise InvalidStateError("You have already submitted an approval share for this release")

    try:
        parsed_share = shamir.parse_share(share_token)
    except shamir.InvalidShareError as exc:
        record_audit_event(
            db,
            event_type="RELEASE_CUSTODIAN_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={"reason": "MALFORMED_SHARE"},
            commit=True,
        )
        raise FieldValidationError("share", str(exc)) from exc

    submitted_hash = shamir.hash_share_token(share_token)
    if parsed_share.index != custodian.share_index or not hmac.compare_digest(
        submitted_hash, custodian.share_hash
    ):
        record_audit_event(
            db,
            event_type="RELEASE_CUSTODIAN_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "reason": "SHARE_CUSTODIAN_BINDING_MISMATCH",
                "custodian_slot": custodian.share_index,
            },
            commit=True,
        )
        raise ForbiddenError(
            "Submitted key share does not match your authenticated custodian slot"
        )

    existing_slot = db.scalar(
        select(ReleaseCustodianApproval.id).where(
            ReleaseCustodianApproval.release_id == release.id,
            ReleaseCustodianApproval.share_index == custodian.share_index,
        )
    )
    if existing_slot is not None:
        raise InvalidStateError("A share for this custodian slot has already been accepted")

    try:
        mem_count = share_vault.add_share(
            release_public_id=release.public_id,
            assignment_public_id=release.assignment.public_id,
            custodian_user_id=custodian_user.id,
            share_index=custodian.share_index,
            share_token=parsed_share.encode(),
            ttl_seconds=settings.release_share_session_ttl_seconds,
        )
    except TimeoutError as exc:
        release.status = ReleaseStatus.EXPIRED
        release.failure_reason = str(exc)
        release.updated_at = now
        share_vault.wipe_session(release.public_id)
        db.commit()
        raise InvalidStateError(str(exc)) from exc
    except ValueError as exc:
        raise InvalidStateError(str(exc)) from exc

    approval = ReleaseCustodianApproval(
        release_id=release.id,
        custodian_id=custodian.id,
        user_id=custodian_user.id,
        share_index=custodian.share_index,
        approved_at=now,
    )
    db.add(approval)
    release.updated_at = now

    threshold_reached = mem_count >= release.required_threshold
    if threshold_reached:
        release.status = ReleaseStatus.AUTHORIZED
        release.authorized_at = now

    try:
        record_audit_event(
            db,
            event_type="RELEASE_CUSTODIAN_APPROVED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "assignment_public_id": release.assignment.public_id,
                "centre_code": release.centre.centre_code,
                "custodian_slot": custodian.share_index,
                "approvals_collected": mem_count,
                "required_threshold": release.required_threshold,
            },
        )
        if threshold_reached:
            record_audit_event(
                db,
                event_type="RELEASE_AUTHORIZED",
                actor_user_id=custodian_user.id,
                actor_username=custodian_user.username,
                target_type="RELEASE",
                target_ref=release.public_id,
                details={
                    "assignment_public_id": release.assignment.public_id,
                    "centre_code": release.centre.centre_code,
                    "approvals_collected": mem_count,
                },
            )
        db.commit()
    except Exception:
        share_vault.wipe_session(release.public_id)
        db.rollback()
        raise

    return _load_release_full(db, release.id)


def _fail_release_and_wipe(
    db: Session,
    *,
    release: AssignmentRelease,
    actor: User,
    event_type: str,
    reason: str,
    verification_checks: list[dict[str, object]] | None = None,
    revocation_check_status: str | None = None,
) -> None:
    share_vault.wipe_session(release.public_id)
    released_paper_store.wipe_release(release.public_id)
    now = utc_now()
    release.status = ReleaseStatus.FAILED
    release.failure_reason = reason
    release.updated_at = now
    if verification_checks is not None:
        release.verification_checks_json = json.dumps(verification_checks, sort_keys=True)
    if revocation_check_status is not None:
        release.revocation_check_status = revocation_check_status
    try:
        record_audit_event(
            db,
            event_type=event_type,
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "assignment_public_id": release.assignment.public_id,
                "centre_code": release.centre.centre_code,
                "reason": reason,
            },
        )
        record_audit_event(
            db,
            event_type="RELEASE_DECRYPTION_FAILED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "assignment_public_id": release.assignment.public_id,
                "centre_code": release.centre.centre_code,
                "reason": reason,
            },
        )
        db.commit()
    except Exception:
        share_vault.wipe_session(release.public_id)
        released_paper_store.wipe_release(release.public_id)
        db.rollback()
        raise


def _diagnose_faulty_share_slots(
    share_tuples: list[tuple[int, str]],
    *,
    threshold: int,
    expected_public_key_b64: str,
    expected_check_hmac: str,
) -> list[int]:
    """Identify faulty custodian share indices via subset combinations when >threshold shares exist."""
    parsed = [(idx, shamir.parse_share(tok)) for idx, tok in share_tuples]
    valid_slots: set[int] = set()
    if len(parsed) > threshold:
        for combo in itertools.combinations(parsed, threshold):
            priv_buf: bytearray | None = None
            try:
                priv_buf = bytearray(
                    shamir.reconstruct_secret(
                        [item[1] for item in combo],
                        threshold=threshold,
                        secret_length=32,
                    )
                )
                if envelope.verify_master_private_and_public_key(
                    priv_buf,
                    expected_public_key_b64=expected_public_key_b64,
                    expected_check_hmac=expected_check_hmac,
                ):
                    for idx, _sh in combo:
                        valid_slots.add(idx)
            except Exception:
                continue
            finally:
                _wipe_bytearray(priv_buf)
    return [idx for idx, _ in parsed if idx not in valid_slots]


def trigger_release_and_decrypt(
    db: Session,
    *,
    release_public_id: str,
    actor: User,
    assignment_public_id: str | None = None,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    """Verify SEP3B package offline/online, reconstruct X25519 master key, and decrypt payload strictly in memory."""
    settings = get_settings()
    release = _get_release_by_public_id(
        db,
        release_public_id=release_public_id,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    now = utc_now()

    if release.status == ReleaseStatus.DECRYPTED:
        raise InvalidStateError("Repeat release is rejected: paper is already decrypted")
    if release.status != ReleaseStatus.AUTHORIZED:
        raise InvalidStateError(
            f"Release must be AUTHORIZED with {release.required_threshold} custodian shares (current: {release.status.value})"
        )
    if release.auth_code is None or release.auth_code.status != AuthCodeStatus.USED:
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason="Bound authorization code is missing or revoked",
        )
        raise InvalidStateError("Bound authorization code is no longer valid")

    assignment = _load_assignment_full(
        db, assignment_public_id=release.assignment.public_id
    )
    _validate_exam_window(db, assignment=assignment, actor=actor, now=now)

    # Check in-memory shares exist before attempting verification
    if not share_vault.is_active_and_unexpired(release.public_id):
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_SHARE_SESSION_EXPIRED",
            reason="In-memory custodian shares expired or were lost after restart",
        )
        raise InvalidStateError("In-memory custodian shares expired; re-arm release")

    try:
        share_tuples = share_vault.read_shares_copy(release.public_id)
    except Exception as exc:
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_SHARE_SESSION_EXPIRED",
            reason=str(exc),
        )
        raise InvalidStateError("Unable to read in-memory custodian shares") from exc

    if len(share_tuples) < release.required_threshold:
        raise InvalidStateError("Insufficient custodian shares in memory")

    # Package lookup (strictly verify current, non-revoked/non-superseded BEFORE any key reconstruction)
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.exam_session),
            joinedload(ExamPackage.assignment),
            joinedload(ExamPackage.paper),
            joinedload(ExamPackage.batch),
        )
        .where(ExamPackage.id == release.package_id)
    )
    if pkg is None or not pkg.is_current or pkg.status in {
        PackageStatus.REVOKED,
        PackageStatus.SUPERSEDED,
        PackageStatus.FAILED,
    }:
        reason = (
            f"Package is {pkg.status.value} / current={pkg.is_current}"
            if pkg is not None
            else "Bound package not found"
        )
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason=reason,
        )
        raise InvalidStateError(f"Package verification failed before key use: {reason}")

    # Find completed centre download
    completed_dl = db.scalar(
        select(PackageDownload)
        .where(
            PackageDownload.package_id == pkg.id,
            PackageDownload.centre_id == assignment.centre_id,
            PackageDownload.status == PackageDownloadStatus.COMPLETED,
        )
        .order_by(PackageDownload.id.desc())
        .limit(1)
    )
    if completed_dl is None or not completed_dl.centre_storage_path:
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason="Package has not completed download to the centre package store",
        )
        raise InvalidStateError("Encrypted package is not downloaded to the centre store")

    centre_store = get_centre_store(settings)
    if not centre_store.exists(completed_dl.centre_storage_path):
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason="Encrypted package file is missing from the centre store",
        )
        raise InvalidStateError("Encrypted package file missing from centre store")

    # Transition to VERIFYING state cleanly in DB before verification
    release.status = ReleaseStatus.VERIFYING
    release.updated_at = now
    db.flush()

    local_pkg_path = centre_store.resolve_safe(completed_dl.centre_storage_path)
    trusted_keys = _trusted_keys_map(db)
    trusted_meta = _build_trusted_metadata(pkg)

    is_offline_mode = settings.app_deployment_mode == "OFFLINE_CENTRE"
    online_status_arg = (
        None
        if is_offline_mode
        else {
            "status": pkg.status.value,
            "is_current": pkg.is_current,
            "revoke_reason": pkg.revoke_reason,
        }
    )

    ver_result = verify_package_file(
        package_path=local_pkg_path,
        trusted_public_keys=trusted_keys,
        expected=trusted_meta,
        max_bytes=settings.package_max_bytes,
        online_status=online_status_arg,
    )
    checks_serialized = [
        {
            "name": c.name,
            "status": c.status,
            "detail": c.detail,
            "checked_at": c.checked_at,
        }
        for c in ver_result.checks
    ]
    rev_check_status = (
        "OFFLINE_NOT_CHECKED_ALLOWED"
        if (is_offline_mode and settings.offline_allow_unchecked_revocation)
        else (
            "OFFLINE_NOT_CHECKED_BLOCKED"
            if is_offline_mode
            else "ONLINE_CHECKED"
        )
    )

    if is_offline_mode and not settings.offline_allow_unchecked_revocation:
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason="Offline revocation status NOT CHECKED blocked by strict revocation policy",
            verification_checks=checks_serialized,
            revocation_check_status=rev_check_status,
        )
        raise InvalidStateError(
            "Offline revocation status cannot be verified and OFFLINE_ALLOW_UNCHECKED_REVOCATION is false"
        )

    if ver_result.overall_status != "PASS":
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_VERIFICATION_FAILED",
            reason=ver_result.failure_reason or "SEP3B package verification failed",
            verification_checks=checks_serialized,
            revocation_check_status=rev_check_status,
        )
        raise InvalidStateError(
            f"SEP3B package verification failed before key use: {ver_result.failure_reason}"
        )

    release.verified_at = now
    release.verification_checks_json = json.dumps(checks_serialized, sort_keys=True)
    release.revocation_check_status = rev_check_status
    record_audit_event(
        db,
        event_type="RELEASE_VERIFIED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RELEASE",
        target_ref=release.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "package_public_id": pkg.public_id,
            "revocation_check_status": rev_check_status,
        },
    )

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        _fail_release_and_wipe(
            db,
            release=release,
            actor=actor,
            event_type="RELEASE_KEY_VERIFICATION_FAILED",
            reason="Master key configuration missing",
            verification_checks=checks_serialized,
            revocation_check_status=rev_check_status,
        )
        raise InvalidStateError("Master key configuration is missing")

    # Parse verified container & reconstruct master private key strictly in bytearray
    parsed_container = parse_container(
        local_pkg_path.read_bytes(), max_bytes=settings.package_max_bytes
    )
    priv_buf: bytearray | None = None
    plaintext_buf: bytearray | None = None
    handle_created = False

    try:
        try:
            priv_buf = bytearray(
                shamir.reconstruct_secret(
                    [shamir.parse_share(tok) for _, tok in share_tuples],
                    threshold=release.required_threshold,
                    secret_length=32,
                )
            )
        except shamir.ShamirError as exc:
            _fail_release_and_wipe(
                db,
                release=release,
                actor=actor,
                event_type="RELEASE_KEY_VERIFICATION_FAILED",
                reason=f"Shamir reconstruction error: {exc}",
            )
            raise InvalidStateError("Master key reconstruction failed") from exc

        if not envelope.verify_master_private_and_public_key(
            priv_buf,
            expected_public_key_b64=master_cfg.public_key_b64,
            expected_check_hmac=master_cfg.priv_key_check_hmac,
        ):
            faulty_slots = _diagnose_faulty_share_slots(
                share_tuples,
                threshold=release.required_threshold,
                expected_public_key_b64=master_cfg.public_key_b64,
                expected_check_hmac=master_cfg.priv_key_check_hmac,
            )
            _fail_release_and_wipe(
                db,
                release=release,
                actor=actor,
                event_type="RELEASE_KEY_VERIFICATION_FAILED",
                reason=f"Reconstructed key failed public-key verification (suspect slots: {faulty_slots})",
            )
            raise InvalidStateError(
                f"Reconstructed master key failed public-key verification (faulty slots: {faulty_slots})"
            )

        try:
            plaintext_buf = envelope.unwrap_and_decrypt_phase3b_package(
                master_private_bytes=priv_buf,
                wrapped_key_block=parsed_container.wrapped_key_block,
                payload_nonce=parsed_container.payload_nonce,
                ciphertext=parsed_container.ciphertext,
                centre_id=assignment.centre.public_id,
                session_id=assignment.exam_session.public_id,
                assignment_id=assignment.public_id,
                paper_id=pkg.paper.public_id,
                paper_batch_id=pkg.batch.public_id,
                package_id=pkg.public_id,
                package_version=pkg.version,
                format_version=pkg.format_version,
            )
        except envelope.EnvelopeDecryptionError as exc:
            _fail_release_and_wipe(
                db,
                release=release,
                actor=actor,
                event_type="RELEASE_DECRYPTION_FAILED",
                reason=str(exc),
            )
            raise InvalidStateError("Package decryption failed") from exc

        try:
            decrypted_obj = json.loads(bytes(plaintext_buf).decode("utf-8"))
        except Exception as exc:
            _wipe_bytearray(plaintext_buf)
            _fail_release_and_wipe(
                db,
                release=release,
                actor=actor,
                event_type="RELEASE_DECRYPTION_FAILED",
                reason="Decrypted payload JSON is malformed",
            )
            raise InvalidStateError("Decrypted payload is corrupted") from exc

        if (
            decrypted_obj.get("assignment_id") != assignment.public_id
            or decrypted_obj.get("centre_id") != assignment.centre.public_id
            or decrypted_obj.get("session_id") != assignment.exam_session.public_id
            or decrypted_obj.get("package_id") != pkg.public_id
            or int(decrypted_obj.get("package_version", -1)) != pkg.version
            or decrypted_obj.get("paper_id") != pkg.paper.public_id
            or decrypted_obj.get("batch_id") != pkg.batch.public_id
            or any("correct_option" in q for q in decrypted_obj.get("questions", []))
        ):
            _wipe_bytearray(plaintext_buf)
            _fail_release_and_wipe(
                db,
                release=release,
                actor=actor,
                event_type="RELEASE_DECRYPTION_FAILED",
                reason="Decrypted payload binding check failed",
            )
            raise InvalidStateError("Decrypted payload failed internal binding verification")

        q_count = len(decrypted_obj.get("questions", []))
        del decrypted_obj

        handle_ttl = settings.release_handle_ttl_seconds
        expires_at = now + timedelta(seconds=handle_ttl)
        released_paper_store.put_handle(
            release_public_id=release.public_id,
            assignment_public_id=assignment.public_id,
            centre_public_id=assignment.centre.public_id,
            package_public_id=pkg.public_id,
            package_version=pkg.version,
            paper_public_id=pkg.paper.public_id,
            question_count=q_count,
            payload_buffer=plaintext_buf,
            ttl_seconds=handle_ttl,
        )
        handle_created = True

        release.status = ReleaseStatus.DECRYPTED
        release.decrypted_at = now
        release.expires_at = expires_at
        release.failure_reason = None
        release.updated_at = now

        record_audit_event(
            db,
            event_type="RELEASE_DECRYPTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=release.public_id,
            details={
                "assignment_public_id": assignment.public_id,
                "centre_code": assignment.centre.centre_code,
                "package_public_id": pkg.public_id,
                "package_version": pkg.version,
                "question_count": q_count,
                "ttl_seconds": handle_ttl,
            },
        )
        from app.services import recovery_service

        recovery_service.finalize_recovery_on_fresh_release(
            db,
            assignment=assignment,
            release=release,
            actor=actor,
        )
        db.commit()
    except Exception:
        if handle_created:
            released_paper_store.wipe_release(release.public_id)
        else:
            _wipe_bytearray(plaintext_buf)
        db.rollback()
        raise
    finally:
        _wipe_bytearray(priv_buf)
        share_vault.wipe_session(release.public_id)

    return _load_release_full(db, release.id)


def revoke_release(
    db: Session,
    *,
    release_public_id: str,
    reason: str,
    actor: User,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    release = _get_release_by_public_id(
        db,
        release_public_id=release_public_id,
        centre_public_id=centre_public_id,
    )
    if release.status == ReleaseStatus.REVOKED:
        raise InvalidStateError("Release is already revoked")

    now = utc_now()
    share_vault.wipe_session(release.public_id)
    released_paper_store.wipe_release(release.public_id)

    release.status = ReleaseStatus.REVOKED
    release.revoked_by = actor.id
    release.revoked_at = now
    release.revoke_reason = reason
    release.expires_at = None
    release.updated_at = now

    if release.auth_code is not None and release.auth_code.status == AuthCodeStatus.ACTIVE:
        release.auth_code.status = AuthCodeStatus.REVOKED
        release.auth_code.revoked_by = actor.id
        release.auth_code.revoked_at = now
        release.auth_code.revoke_reason = f"Release revoked: {reason}"

    record_audit_event(
        db,
        event_type="RELEASE_REVOKED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RELEASE",
        target_ref=release.public_id,
        details={
            "assignment_public_id": release.assignment.public_id,
            "centre_code": release.centre.centre_code,
            "reason": reason,
        },
    )
    db.commit()
    return _load_release_full(db, release.id)


def rearm_release_for_rerelease(
    db: Session,
    *,
    release_public_id: str,
    reason: str,
    actor: User,
    centre_public_id: str | None = None,
) -> AssignmentRelease:
    """Explicit admin recovery after INTERRUPTED, FAILED, EXPIRED, or REVOKED requiring a fresh code & 3 fresh shares."""
    release = _get_release_by_public_id(
        db,
        release_public_id=release_public_id,
        centre_public_id=centre_public_id,
    )
    if release.status == ReleaseStatus.DECRYPTED:
        raise InvalidStateError(
            "Active DECRYPTED release cannot be re-armed; revoke it first or reject repeat release"
        )
    if release.status not in {
        ReleaseStatus.INTERRUPTED,
        ReleaseStatus.FAILED,
        ReleaseStatus.REVOKED,
        ReleaseStatus.EXPIRED,
    }:
        raise InvalidStateError(
            f"Release in status {release.status.value} does not require re-arming"
        )

    now = utc_now()
    share_vault.wipe_session(release.public_id)
    released_paper_store.wipe_release(release.public_id)

    db.execute(
        delete(ReleaseCustodianApproval).where(
            ReleaseCustodianApproval.release_id == release.id
        )
    )
    release.status = ReleaseStatus.PENDING
    release.auth_code_id = None
    release.package_id = None
    release.initiated_by = None
    release.initiated_at = None
    release.code_verified_at = None
    release.verified_at = None
    release.authorized_at = None
    release.decrypted_at = None
    release.expires_at = None
    release.verification_checks_json = None
    release.revocation_check_status = None
    release.failure_reason = None
    release.revoked_by = None
    release.revoked_at = None
    release.revoke_reason = None
    release.updated_at = now

    record_audit_event(
        db,
        event_type="RELEASE_REARMED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RELEASE",
        target_ref=release.public_id,
        details={
            "assignment_public_id": release.assignment.public_id,
            "centre_code": release.centre.centre_code,
            "reason": reason,
        },
    )
    db.commit()
    return _load_release_full(db, release.id)


def abort_releases_for_revocation(
    db: Session,
    *,
    assignment_id: int | None = None,
    package_id: int | None = None,
    centre_id: int | None = None,
    actor: User,
    reason: str,
) -> int:
    """Called when a centre, assignment, or package is deactivated/revoked to wipe active releases."""
    filters = [
        AssignmentRelease.status.in_(
            [
                ReleaseStatus.PENDING,
                ReleaseStatus.VERIFYING,
                ReleaseStatus.AUTHORIZED,
                ReleaseStatus.DECRYPTED,
            ]
        )
    ]
    if assignment_id is not None:
        filters.append(AssignmentRelease.assignment_id == assignment_id)
    if package_id is not None:
        filters.append(AssignmentRelease.package_id == package_id)
    if centre_id is not None:
        filters.append(AssignmentRelease.centre_id == centre_id)

    active_releases = list(db.scalars(select(AssignmentRelease).where(*filters)).all())
    now = utc_now()
    for rel in active_releases:
        share_vault.wipe_session(rel.public_id)
        released_paper_store.wipe_release(rel.public_id)
        rel.status = ReleaseStatus.REVOKED
        rel.revoked_by = actor.id
        rel.revoked_at = now
        rel.revoke_reason = reason
        rel.expires_at = None
        rel.updated_at = now
        record_audit_event(
            db,
            event_type="RELEASE_REVOKED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RELEASE",
            target_ref=rel.public_id,
            details={"reason": reason},
        )
    # Also revoke any ACTIVE unused auth codes matching the invalidated target
    code_filters = [CentreAuthCode.status == AuthCodeStatus.ACTIVE]
    if assignment_id is not None:
        code_filters.append(CentreAuthCode.assignment_id == assignment_id)
    if package_id is not None:
        code_filters.append(CentreAuthCode.package_id == package_id)
    if centre_id is not None:
        code_filters.append(CentreAuthCode.centre_id == centre_id)
    for code in list(db.scalars(select(CentreAuthCode).where(*code_filters)).all()):
        code.status = AuthCodeStatus.REVOKED
        code.revoked_by = actor.id
        code.revoked_at = now
        code.revoke_reason = reason
        record_audit_event(
            db,
            event_type="CENTRE_AUTH_CODE_REVOKED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="AUTH_CODE",
            target_ref=code.public_id,
            details={"reason": reason},
        )
    return len(active_releases)


def recover_interrupted_releases(db: Session) -> int:
    """On server startup, mark any release left in-flight/decrypted as INTERRUPTED since memory was lost."""
    inflight = list(
        db.scalars(
            select(AssignmentRelease).where(
                AssignmentRelease.status.in_(
                    [
                        ReleaseStatus.PENDING,
                        ReleaseStatus.VERIFYING,
                        ReleaseStatus.AUTHORIZED,
                        ReleaseStatus.DECRYPTED,
                    ]
                )
            )
        ).all()
    )
    count = 0
    now = utc_now()
    for rel in inflight:
        # PENDING prior to auth code verification doesn't hold ephemeral shares yet
        if rel.status == ReleaseStatus.PENDING and rel.code_verified_at is None:
            continue
        prev_state = rel.status.value
        rel.status = ReleaseStatus.INTERRUPTED
        rel.failure_reason = (
            f"Server restart interrupted release in {prev_state} state; in-memory keys and shares lost"
        )
        rel.expires_at = None
        rel.updated_at = now
        record_audit_event(
            db,
            event_type="RELEASE_INTERRUPTED",
            actor_user_id=None,
            actor_username="system",
            target_type="RELEASE",
            target_ref=rel.public_id,
            details={"previous_status": prev_state},
        )
        count += 1
    if count:
        db.commit()
    return count


def get_released_paper_handle(
    db: Session, *, release_public_id: str
) -> ReleasedPaperHandle | None:
    """Internal Phase 3D interface returning the live in-memory decrypted handle if DB & TTL are active."""
    rel = db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.public_id == release_public_id)
    )
    if rel is None or rel.status != ReleaseStatus.DECRYPTED:
        return None
    handle = released_paper_store.get_handle(release_public_id)
    if handle is None:
        return None
    return handle
