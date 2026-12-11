"""Admin TOTP enrollment, step-up edit tokens, paper limits, question attribution, and anomaly flagging."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.auth import verify_password
from app.core.config import VALID_LEAK_SETTER_SCOPES, get_settings
from app.core.permissions import SessionContext
from app.models import (
    AdminEditToken,
    AdminRecoveryCode,
    AdminTotpCredential,
    AlertAcknowledgement,
    AuditLog,
    CreatedVia,
    LeakInvestigationCase,
    LeakReport,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionEditAction,
    QuestionEditHistory,
    QuestionSecurityStatus,
    QuestionStatus,
    StepupAttemptCounter,
    StepupScopeType,
    SystemSecuritySetting,
    User,
    UserRole,
    UserSession,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.question import QuestionCreate, QuestionUpdate
from app.security.audit import record_audit_event
from app.security.auth_code import resolve_auth_hmac_key
from app.security.totp import (
    TOTP_ISSUER,
    build_otpauth_uri,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    generate_totp_secret_b32,
    verify_recovery_code_hash,
    verify_totp_code,
)
from app.services import fingerprint_service, question_service
from app.services.exceptions import (
    AuthenticationError,
    DuplicateQuestionError,
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RateLimitError,
)

DEFAULT_SETTER_LIMIT_PER_PAPER = 6
PAPER_CAP_SETTING_KEY = "paper_question_cap"
LEAK_SETTER_SCOPE_SETTING_KEY = "leak_setter_scope"


def _ensure_utc(dt):
    if dt is None:
        return None
    from datetime import timezone

    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _wipe_bytearray(buf: bytearray | None) -> None:
    if buf is not None:
        for i in range(len(buf)):
            buf[i] = 0


def _compute_edit_token_hash(raw_token: str) -> str:
    settings = get_settings()
    key = resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    return hmac.new(key, b"ADMIN-STEPUP-TOKEN:" + raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


# --- Paper lookup helper ---


def resolve_paper_by_ref(db: Session, paper_ref: str) -> Paper:
    """Resolve a Paper by opaque `public_id` or numeric `id` string."""
    cleaned = paper_ref.strip()
    stmt = (
        select(Paper)
        .options(
            joinedload(Paper.batch).joinedload(PaperBatch.config),
            joinedload(Paper.batch).joinedload(PaperBatch.job),
            joinedload(Paper.batch).joinedload(PaperBatch.creator),
            joinedload(Paper.creator),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.topic),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.setter),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.author),
        )
    )
    paper = db.scalar(stmt.where(Paper.public_id == cleaned))
    if paper is None and cleaned.isdigit():
        paper = db.scalar(stmt.where(Paper.id == int(cleaned)))
    if paper is None:
        raise NotFoundError("Examination paper not found")
    return paper


# --- TOTP Enrollment & Status (ADMIN only) ---


def get_totp_status(db: Session, *, admin: User) -> dict[str, object]:
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can manage TOTP credentials")
    cred = db.scalar(
        select(AdminTotpCredential).where(AdminTotpCredential.user_id == admin.id)
    )
    unused_codes = int(
        db.scalar(
            select(func.count())
            .select_from(AdminRecoveryCode)
            .where(
                AdminRecoveryCode.user_id == admin.id,
                AdminRecoveryCode.used_at.is_(None),
            )
        )
        or 0
    )
    return {
        "enrolled": bool(cred and cred.is_enabled),
        "pending_confirmation": bool(cred and not cred.is_enabled),
        "unused_recovery_codes_count": unused_codes if (cred and cred.is_enabled) else 0,
    }


def start_totp_enrollment(db: Session, *, admin: User) -> dict[str, str]:
    """Generate encrypted pending TOTP credential; otpauth URI shown once before confirmation."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can enroll TOTP")
    existing = db.scalar(
        select(AdminTotpCredential).where(AdminTotpCredential.user_id == admin.id)
    )
    if existing is not None and existing.is_enabled:
        raise InvalidStateError("TOTP is already enrolled for this administrator account")

    settings = get_settings()
    secret_b32 = generate_totp_secret_b32()
    sealed_json = encrypt_totp_secret(
        secret_b32=secret_b32,
        user_id=admin.id,
        username=admin.username,
        base_secret=settings.jwt_secret_key.encode("utf-8"),
    )
    now = utc_now()
    if existing is None:
        cred = AdminTotpCredential(
            user_id=admin.id,
            is_enabled=False,
            encrypted_secret_json=sealed_json,
            last_used_step=None,
            created_at=now,
            updated_at=now,
        )
        db.add(cred)
    else:
        existing.encrypted_secret_json = sealed_json
        existing.last_used_step = None
        existing.updated_at = now

    record_audit_event(
        db,
        event_type="ADMIN_TOTP_ENROLL_STARTED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="USER",
        target_ref=admin.username,
        details={"issuer": TOTP_ISSUER},
    )
    db.commit()

    return {
        "otpauth_uri": build_otpauth_uri(username=admin.username, secret_b32=secret_b32),
        "issuer": TOTP_ISSUER,
        "account_name": f"{TOTP_ISSUER}:{admin.username}",
        "notice": "Scan QR or import otpauth URI once, then confirm with a 6-digit code. Secret is never displayed again.",
    }


def confirm_totp_enrollment(
    db: Session, *, admin: User, totp_code: str
) -> dict[str, object]:
    """Confirm pending TOTP enrollment with one valid code and issue 8 Argon2id recovery codes once."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can enroll TOTP")
    cred = db.scalar(
        select(AdminTotpCredential).where(AdminTotpCredential.user_id == admin.id)
    )
    if cred is None:
        raise InvalidStateError("No pending TOTP enrollment found")
    if cred.is_enabled:
        raise InvalidStateError("TOTP is already enrolled for this administrator account")

    settings = get_settings()
    secret_buf: bytearray | None = None
    try:
        secret_buf = decrypt_totp_secret(
            encrypted_blob_json=cred.encrypted_secret_json,
            user_id=admin.id,
            username=admin.username,
            base_secret=settings.jwt_secret_key.encode("utf-8"),
        )
        matched_step = verify_totp_code(
            bytes(secret_buf).decode("utf-8"),
            totp_code,
            last_used_step=cred.last_used_step,
            window=1,
        )
    finally:
        _wipe_bytearray(secret_buf)

    if matched_step is None:
        record_audit_event(
            db,
            event_type="ADMIN_TOTP_CONFIRM_FAILED",
            actor_user_id=admin.id,
            actor_username=admin.username,
            target_type="USER",
            target_ref=admin.username,
            details={"reason": "INVALID_CODE"},
            commit=True,
        )
        raise AuthenticationError("Invalid verification code")

    now = utc_now()
    cred.is_enabled = True
    cred.last_used_step = matched_step
    cred.confirmed_at = now
    cred.updated_at = now

    db.query(AdminRecoveryCode).filter(AdminRecoveryCode.user_id == admin.id).delete()
    generated = generate_recovery_codes()
    plaintext_codes: list[str] = []
    for display_code, hashed_code in generated:
        plaintext_codes.append(display_code)
        db.add(
            AdminRecoveryCode(
                user_id=admin.id,
                code_hash=hashed_code,
                used_at=None,
                created_at=now,
            )
        )

    record_audit_event(
        db,
        event_type="ADMIN_TOTP_ENROLLED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="USER",
        target_ref=admin.username,
        details={"recovery_codes_issued": len(plaintext_codes)},
    )
    db.commit()
    return {
        "enabled": True,
        "recovery_codes": plaintext_codes,
        "one_time_notice": "Store these 8 recovery codes offline now. They will never be shown again.",
    }


# --- Step-Up Rate Limiting & Token Issuance ---


def _stepup_scopes(username: str, client_ip: str) -> list[tuple[str, str]]:
    return [("USER", username), ("CLIENT_IP", client_ip or "unknown")]


def _check_stepup_rate_limit(
    db: Session, *, username: str, client_ip: str, now
) -> None:
    for scope_type, scope_key in _stepup_scopes(username, client_ip):
        counter = db.scalar(
            select(StepupAttemptCounter).where(
                StepupAttemptCounter.scope_type == scope_type,
                StepupAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            continue
        locked_until = _ensure_utc(counter.locked_until)
        if locked_until is not None and locked_until > now:
            wait = int((locked_until - now).total_seconds()) + 1
            raise RateLimitError(
                "Step-up verification temporarily locked due to repeated failures",
                retry_after_seconds=wait,
            )


def _record_stepup_failure(
    db: Session,
    *,
    admin: User,
    ctx: SessionContext,
    paper_ref: str | None,
    internal_reason: str,
    now,
) -> None:
    settings = get_settings()
    for scope_type, scope_key in _stepup_scopes(admin.username, ctx.source_ip):
        counter = db.scalar(
            select(StepupAttemptCounter).where(
                StepupAttemptCounter.scope_type == scope_type,
                StepupAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            counter = StepupAttemptCounter(
                scope_type=scope_type,
                scope_key=scope_key,
                attempt_count=1,
                first_attempt_at=now,
                locked_until=None,
                updated_at=now,
            )
            db.add(counter)
        else:
            counter.attempt_count += 1
            counter.updated_at = now
        if counter.attempt_count >= settings.stepup_max_attempts:
            counter.locked_until = now + timedelta(seconds=settings.stepup_lockout_seconds)

    record_audit_event(
        db,
        event_type="STEPUP_FAILED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="PAPER" if paper_ref else "ADMIN_STEPUP",
        target_ref=paper_ref or admin.username,
        details={
            "reason_code": internal_reason,
            "session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
            "investigation_flag": "NEEDS_INVESTIGATION",
        },
    )
    db.commit()


def _clear_stepup_counters(db: Session, *, username: str, client_ip: str) -> None:
    for scope_type, scope_key in _stepup_scopes(username, client_ip):
        db.query(StepupAttemptCounter).filter(
            StepupAttemptCounter.scope_type == scope_type,
            StepupAttemptCounter.scope_key == scope_key,
        ).delete()


def issue_edit_token(
    db: Session,
    *,
    admin: User,
    ctx: SessionContext,
    password: str,
    totp_code: str | None = None,
    recovery_code: str | None = None,
    paper_ref: str | None = None,
    target_ref: str | None = None,
    scope_type: StepupScopeType = StepupScopeType.PAPER,
) -> tuple[str, AdminEditToken, str | None, int]:
    """Authenticate password + RFC 6238 TOTP (or recovery code) and mint a short-lived edit token."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can perform edit step-up")
    if not ctx.session_id:
        raise AuthenticationError("Authenticated server session is required for step-up")

    settings = get_settings()
    now = utc_now()
    _check_stepup_rate_limit(db, username=admin.username, client_ip=ctx.source_ip, now=now)

    paper: Paper | None = None
    cleaned_target_ref: str | None = target_ref.strip() if target_ref and target_ref.strip() else None
    if scope_type == StepupScopeType.PAPER:
        if not paper_ref or not paper_ref.strip():
            raise FieldValidationError("paper_ref", "paper_ref is required for PAPER scope")
        paper = resolve_paper_by_ref(db, paper_ref)
    elif scope_type == StepupScopeType.INVESTIGATION:
        if not cleaned_target_ref and paper_ref and paper_ref.strip():
            cleaned_target_ref = paper_ref.strip()
        if not cleaned_target_ref:
            raise FieldValidationError(
                "target_ref", "target_ref (case public_id) is required for INVESTIGATION scope"
            )
    elif scope_type == StepupScopeType.BULK_FALSE_ALARM:
        cleaned_target_ref = cleaned_target_ref or "BULK_FALSE_ALARM"

    cred = db.scalar(
        select(AdminTotpCredential).where(AdminTotpCredential.user_id == admin.id)
    )
    if cred is None or not cred.is_enabled:
        _record_stepup_failure(
            db,
            admin=admin,
            ctx=ctx,
            paper_ref=paper.public_id if paper else None,
            internal_reason="TOTP_NOT_ENROLLED",
            now=now,
        )
        raise InvalidStateError("TOTP enrollment is required before admin step-up")

    password_ok = verify_password(password, admin.password_hash)
    second_factor_ok = False
    matched_step: int | None = None
    used_recovery: AdminRecoveryCode | None = None
    failure_reason = "INVALID_CREDENTIALS"

    if totp_code and totp_code.strip():
        secret_buf: bytearray | None = None
        try:
            secret_buf = decrypt_totp_secret(
                encrypted_blob_json=cred.encrypted_secret_json,
                user_id=admin.id,
                username=admin.username,
                base_secret=settings.jwt_secret_key.encode("utf-8"),
            )
            matched_step = verify_totp_code(
                bytes(secret_buf).decode("utf-8"),
                totp_code,
                last_used_step=cred.last_used_step,
                window=1,
            )
            if matched_step is not None:
                second_factor_ok = True
            else:
                # Check whether code was valid in window without replay block for audit detail ONLY
                no_replay_match = verify_totp_code(
                    bytes(secret_buf).decode("utf-8"),
                    totp_code,
                    last_used_step=None,
                    window=1,
                )
                if no_replay_match is not None:
                    failure_reason = "TOTP_REPLAY_OR_STALE_STEP"
        finally:
            _wipe_bytearray(secret_buf)
    elif recovery_code and recovery_code.strip():
        unused_rows = list(
            db.scalars(
                select(AdminRecoveryCode).where(
                    AdminRecoveryCode.user_id == admin.id,
                    AdminRecoveryCode.used_at.is_(None),
                )
            ).all()
        )
        for row in unused_rows:
            if verify_recovery_code_hash(recovery_code, row.code_hash):
                used_recovery = row
                second_factor_ok = True
                break
    else:
        failure_reason = "MISSING_SECOND_FACTOR"

    if not password_ok or not second_factor_ok:
        # Never disclose externally which factor failed
        _record_stepup_failure(
            db,
            admin=admin,
            ctx=ctx,
            paper_ref=paper.public_id if paper else None,
            internal_reason=failure_reason if password_ok else "INVALID_PASSWORD_OR_FACTOR",
            now=now,
        )
        raise AuthenticationError("Invalid step-up credentials")

    if matched_step is not None:
        cred.last_used_step = matched_step
        cred.updated_at = now
    if used_recovery is not None:
        used_recovery.used_at = now

    _clear_stepup_counters(db, username=admin.username, client_ip=ctx.source_ip)

    raw_token = secrets.token_urlsafe(32)
    token_hash = _compute_edit_token_hash(raw_token)
    ttl = settings.stepup_token_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)

    tok = AdminEditToken(
        public_id=new_uuid(),
        user_id=admin.id,
        session_id=ctx.session_id,
        scope_type=scope_type,
        paper_id=paper.id if paper else None,
        target_ref=cleaned_target_ref,
        token_hash=token_hash,
        source_ip=ctx.source_ip,
        device_fingerprint=ctx.device_fingerprint,
        expires_at=expires_at,
        revoked_at=None,
        created_at=now,
    )
    db.add(tok)
    record_audit_event(
        db,
        event_type="STEPUP_GRANTED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="PAPER" if paper else scope_type.value,
        target_ref=paper.public_id if paper else (cleaned_target_ref or PAPER_CAP_SETTING_KEY),
        details={
            "scope_type": scope_type.value,
            "session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
            "used_recovery_code": used_recovery is not None,
            "ttl_seconds": ttl,
        },
    )
    db.commit()
    db.refresh(tok)
    return raw_token, tok, (paper.public_id if paper else None), ttl


def require_valid_edit_token(
    db: Session,
    *,
    admin: User,
    ctx: SessionContext,
    raw_token: str | None,
    expected_scope: StepupScopeType = StepupScopeType.PAPER,
    paper_id: int | None = None,
    expected_target_ref: str | None = None,
    alternate_target_ref: str | None = None,
    allow_investigation_or_paper_id: int | None = None,
) -> AdminEditToken:
    """Enforce a valid, unrevoked, unexpired, session-bound, target-scoped step-up edit token."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can use step-up edit tokens")
    if not raw_token or not raw_token.strip():
        raise ForbiddenError("Admin step-up verification (TOTP + password) is required for this action")
    if not ctx.session_id:
        raise ForbiddenError("Active server session is required for step-up edit token")

    token_hash = _compute_edit_token_hash(raw_token.strip())
    tok = db.scalar(select(AdminEditToken).where(AdminEditToken.token_hash == token_hash))
    now = utc_now()

    reject_reason: str | None = None
    if tok is None:
        reject_reason = "TOKEN_UNKNOWN"
    elif tok.revoked_at is not None:
        reject_reason = "TOKEN_REVOKED"
    elif _ensure_utc(tok.expires_at) <= now:  # type: ignore[operator]
        reject_reason = "TOKEN_EXPIRED"
    elif tok.user_id != admin.id:
        reject_reason = "TOKEN_USER_MISMATCH"
    elif tok.session_id != ctx.session_id:
        reject_reason = "TOKEN_SESSION_MISMATCH"
    else:
        if expected_scope == StepupScopeType.INVESTIGATION:
            accepted_refs = {r for r in (expected_target_ref, alternate_target_ref) if r}
            ok_inv = (
                tok.scope_type == StepupScopeType.INVESTIGATION
                and bool(accepted_refs)
                and tok.target_ref in accepted_refs
            )
            ok_paper = (
                tok.scope_type == StepupScopeType.PAPER
                and allow_investigation_or_paper_id is not None
                and tok.paper_id == allow_investigation_or_paper_id
            )
            if not (ok_inv or ok_paper):
                reject_reason = "TOKEN_SCOPE_MISMATCH"
        elif tok.scope_type != expected_scope:
            reject_reason = "TOKEN_SCOPE_MISMATCH"
        elif expected_scope == StepupScopeType.PAPER and tok.paper_id != paper_id:
            reject_reason = "TOKEN_PAPER_SCOPE_MISMATCH"

    if reject_reason is not None:
        record_audit_event(
            db,
            event_type="STEPUP_TOKEN_REJECTED",
            actor_user_id=admin.id,
            actor_username=admin.username,
            target_type="PAPER" if paper_id else "SYSTEM_SETTING",
            target_ref=str(paper_id or PAPER_CAP_SETTING_KEY),
            details={
                "reason_code": reject_reason,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
            },
            commit=True,
        )
        raise ForbiddenError(f"Step-up edit token rejected ({reject_reason})")

    assert tok is not None
    return tok


def require_bulk_or_paper_edit_token(
    db: Session,
    *,
    admin: User,
    ctx: SessionContext,
    raw_token: str | None,
) -> AdminEditToken:
    """Validate a step-up token for bulk false-alarm unlock (accepts BULK_FALSE_ALARM or PAPER scope)."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can use step-up edit tokens")
    if not raw_token or not raw_token.strip():
        raise ForbiddenError(
            "Admin step-up verification (TOTP + password) is required for bulk false-alarm unlock"
        )
    if not ctx.session_id:
        raise ForbiddenError("Active server session is required for step-up edit token")

    token_hash = _compute_edit_token_hash(raw_token.strip())
    tok = db.scalar(select(AdminEditToken).where(AdminEditToken.token_hash == token_hash))
    now = utc_now()

    reject_reason: str | None = None
    if tok is None:
        reject_reason = "TOKEN_UNKNOWN"
    elif tok.revoked_at is not None:
        reject_reason = "TOKEN_REVOKED"
    elif _ensure_utc(tok.expires_at) <= now:  # type: ignore[operator]
        reject_reason = "TOKEN_EXPIRED"
    elif tok.user_id != admin.id:
        reject_reason = "TOKEN_USER_MISMATCH"
    elif tok.session_id != ctx.session_id:
        reject_reason = "TOKEN_SESSION_MISMATCH"
    elif tok.scope_type not in {StepupScopeType.BULK_FALSE_ALARM, StepupScopeType.PAPER}:
        reject_reason = "TOKEN_SCOPE_MISMATCH"

    if reject_reason is not None:
        record_audit_event(
            db,
            event_type="STEPUP_TOKEN_REJECTED",
            actor_user_id=admin.id,
            actor_username=admin.username,
            target_type="BULK_FALSE_ALARM",
            target_ref="BULK_FALSE_ALARM",
            details={
                "reason_code": reject_reason,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
            },
            commit=True,
        )
        raise ForbiddenError(f"Step-up edit token rejected ({reject_reason})")

    assert tok is not None
    return tok


# --- Attribution, History, Caps & Anomaly Detection ---


def record_question_edit_history(
    db: Session,
    *,
    question_id: int,
    paper_id: int | None,
    action: QuestionEditAction,
    author_user_id: int,
    acting_session_id: str | None,
    source_ip: str | None,
    device_fingerprint: str | None,
    created_via: CreatedVia,
) -> QuestionEditHistory:
    """Append-only edit attribution history row (never contains question text or secrets)."""
    row = QuestionEditHistory(
        public_id=new_uuid(),
        question_id=question_id,
        paper_id=paper_id,
        action=action,
        author_user_id=author_user_id,
        acting_session_id=acting_session_id,
        source_ip=source_ip,
        device_fingerprint=device_fingerprint,
        created_via=created_via,
        created_at=utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def get_effective_paper_question_cap(db: Session) -> tuple[int, str | None, object | None]:
    settings = get_settings()
    row = db.get(SystemSecuritySetting, PAPER_CAP_SETTING_KEY)
    if row is None:
        return settings.paper_question_cap, None, None
    updater_name = row.updater.username if row.updater else None
    return int(row.value), updater_name, row.updated_at


def update_paper_question_cap(
    db: Session,
    *,
    new_cap: int,
    admin: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> SystemSecuritySetting:
    """Step-up protected admin setting update for PAPER_QUESTION_CAP."""
    require_valid_edit_token(
        db,
        admin=admin,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.PAPER_CAP,
        paper_id=None,
    )
    old_cap, _, _ = get_effective_paper_question_cap(db)
    now = utc_now()
    row = db.get(SystemSecuritySetting, PAPER_CAP_SETTING_KEY)
    if row is None:
        row = SystemSecuritySetting(
            key=PAPER_CAP_SETTING_KEY,
            value=str(new_cap),
            updated_by=admin.id,
            updated_at=now,
        )
        db.add(row)
    else:
        row.value = str(new_cap)
        row.updated_by = admin.id
        row.updated_at = now

    record_audit_event(
        db,
        event_type="PAPER_QUESTION_CAP_UPDATED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="SYSTEM_SETTING",
        target_ref=PAPER_CAP_SETTING_KEY,
        details={
            "old_cap": old_cap,
            "new_cap": new_cap,
            "session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
        },
    )
    db.commit()
    db.refresh(row)
    return row


def get_effective_leak_setter_scope(db: Session) -> tuple[str, str | None, object | None]:
    settings = get_settings()
    row = db.get(SystemSecuritySetting, LEAK_SETTER_SCOPE_SETTING_KEY)
    if row is None or str(row.value).strip().upper() not in VALID_LEAK_SETTER_SCOPES:
        return settings.leak_setter_scope, None, None
    updater_name = row.updater.username if row.updater else None
    return str(row.value).strip().upper(), updater_name, row.updated_at


def update_leak_setter_scope(
    db: Session,
    *,
    new_scope: str,
    admin: User,
    ctx: SessionContext,
    reason: str | None = None,
) -> SystemSecuritySetting:
    """Admin-only configuration updater for LEAK_SETTER_SCOPE."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can configure leak setter scope")
    cleaned_scope = new_scope.strip().upper()
    if cleaned_scope not in VALID_LEAK_SETTER_SCOPES:
        raise FieldValidationError(
            "leak_setter_scope",
            f"LEAK_SETTER_SCOPE must be one of {', '.join(VALID_LEAK_SETTER_SCOPES)}",
        )
    old_scope, _, _ = get_effective_leak_setter_scope(db)
    now = utc_now()
    row = db.get(SystemSecuritySetting, LEAK_SETTER_SCOPE_SETTING_KEY)
    if row is None:
        row = SystemSecuritySetting(
            key=LEAK_SETTER_SCOPE_SETTING_KEY,
            value=cleaned_scope,
            updated_by=admin.id,
            updated_at=now,
        )
        db.add(row)
    else:
        row.value = cleaned_scope
        row.updated_by = admin.id
        row.updated_at = now

    record_audit_event(
        db,
        event_type="LEAK_SETTER_SCOPE_UPDATED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="SYSTEM_SETTING",
        target_ref=LEAK_SETTER_SCOPE_SETTING_KEY,
        details={
            "old_scope": old_scope,
            "new_scope": cleaned_scope,
            "reason": " ".join(reason.strip().split()) if reason else None,
            "session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
        },
    )
    db.commit()
    db.refresh(row)
    return row
    return row


def _enforce_paper_add_limits(
    db: Session, *, paper: Paper, author: User, ctx: SessionContext
) -> None:
    paper_cap, _, _ = get_effective_paper_question_cap(db)
    total_in_paper = int(
        db.scalar(
            select(func.count())
            .select_from(PaperQuestion)
            .where(PaperQuestion.paper_id == paper.id)
        )
        or 0
    )
    if total_in_paper + 1 > paper_cap:
        db.rollback()
        record_audit_event(
            db,
            event_type="PAPER_LIMIT_EXCEEDED",
            actor_user_id=author.id,
            actor_username=author.username,
            target_type="PAPER",
            target_ref=paper.public_id,
            details={
                "attempted": total_in_paper + 1,
                "cap": paper_cap,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
                "reason_code": "PAPER_CAP_EXCEEDED",
            },
            commit=True,
        )
        raise InvalidStateError(f"Paper cap exceeded {total_in_paper + 1}/{paper_cap}")

    setter_limit = (
        int(paper.batch.config.max_per_setter)
        if paper.batch is not None and paper.batch.config is not None
        else DEFAULT_SETTER_LIMIT_PER_PAPER
    )
    author_count = int(
        db.scalar(
            select(func.count())
            .select_from(PaperQuestion)
            .join(Question, PaperQuestion.question_id == Question.id)
            .where(
                PaperQuestion.paper_id == paper.id,
                func.coalesce(Question.author_user_id, Question.setter_id) == author.id,
            )
        )
        or 0
    )
    if author_count + 1 > setter_limit:
        db.rollback()
        record_audit_event(
            db,
            event_type="SETTER_LIMIT_EXCEEDED",
            actor_user_id=author.id,
            actor_username=author.username,
            target_type="PAPER",
            target_ref=paper.public_id,
            details={
                "setter": author.username,
                "attempted": author_count + 1,
                "limit": setter_limit,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
                "reason_code": "SETTER_LIMIT_EXCEEDED",
            },
            commit=True,
        )
        raise InvalidStateError(
            f"Setter {author.username} exceeded limit {author_count + 1}/{setter_limit}"
        )


def _evaluate_and_record_anomalies(
    db: Session,
    *,
    admin: User,
    ctx: SessionContext,
    paper_ref: str,
    action: QuestionEditAction,
) -> list[str]:
    """Evaluate 4 non-blocking anomaly heuristics; audit each as SUSPICIOUS_EDIT."""
    settings = get_settings()
    now = utc_now()
    fired: list[str] = []

    current_sess = (
        db.scalar(select(UserSession).where(UserSession.public_id == ctx.session_id))
        if ctx.session_id
        else None
    )

    # 1. NEW_DEVICE_OR_IP (skipped during first N baseline sessions, default 3)
    total_admin_sessions = int(
        db.scalar(
            select(func.count())
            .select_from(UserSession)
            .where(UserSession.user_id == admin.id)
        )
        or 0
    )
    if total_admin_sessions > settings.anomaly_baseline_sessions and current_sess is not None:
        prior_sessions = list(
            db.scalars(
                select(UserSession).where(
                    UserSession.user_id == admin.id,
                    UserSession.id < current_sess.id,
                )
            ).all()
        )
        seen_ips = {s.source_ip for s in prior_sessions if s.source_ip}
        seen_fps = {s.device_fingerprint for s in prior_sessions if s.device_fingerprint}
        ip_unseen = bool(ctx.source_ip and ctx.source_ip not in seen_ips)
        fp_unseen = bool(
            ctx.device_fingerprint and ctx.device_fingerprint not in seen_fps
        )
        if ip_unseen or fp_unseen:
            fired.append("NEW_DEVICE_OR_IP")

    # 2. CONCURRENT_ADMIN_SESSION
    active_siblings = list(
        db.scalars(
            select(UserSession).where(
                UserSession.user_id == admin.id,
                UserSession.is_active.is_(True),
                UserSession.public_id != (ctx.session_id or ""),
            )
        ).all()
    )
    for sib in active_siblings:
        if sib.source_ip != ctx.source_ip or (sib.device_fingerprint or "") != (
            ctx.device_fingerprint or ""
        ):
            fired.append("CONCURRENT_ADMIN_SESSION")
            break

    # 3. MATCHES_SETTER_SESSION (within configured lookback days, default 7)
    lookback_start = now - timedelta(days=settings.anomaly_setter_lookback_days)
    setter_sessions = list(
        db.scalars(
            select(UserSession).where(
                UserSession.role == UserRole.SETTER,
                UserSession.created_at >= lookback_start,
            )
        ).all()
    )
    for ss in setter_sessions:
        ip_match = bool(ctx.source_ip and ss.source_ip == ctx.source_ip)
        fp_match = bool(
            ctx.device_fingerprint
            and ss.device_fingerprint
            and ss.device_fingerprint == ctx.device_fingerprint
        )
        if ip_match or fp_match:
            fired.append("MATCHES_SETTER_SESSION")
            break

    # 4. BURST (> N additions within window by one acting session)
    if action == QuestionEditAction.INSERT and ctx.session_id:
        burst_start = now - timedelta(seconds=settings.anomaly_burst_window_seconds)
        insert_count = int(
            db.scalar(
                select(func.count())
                .select_from(QuestionEditHistory)
                .where(
                    QuestionEditHistory.acting_session_id == ctx.session_id,
                    QuestionEditHistory.action == QuestionEditAction.INSERT,
                    QuestionEditHistory.created_via == CreatedVia.ADMIN_STEPUP,
                    QuestionEditHistory.created_at >= burst_start,
                )
            )
            or 0
        )
        if insert_count > settings.anomaly_burst_max_additions:
            fired.append("BURST")

    for reason_code in fired:
        record_audit_event(
            db,
            event_type="SUSPICIOUS_EDIT",
            actor_user_id=admin.id,
            actor_username=admin.username,
            target_type="PAPER",
            target_ref=paper_ref,
            details={
                "reason_code": reason_code,
                "action": action.value,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
                "device_fingerprint": ctx.device_fingerprint,
                "investigation_flag": "NEEDS_INVESTIGATION",
            },
        )
    return fired


def _refresh_paper_manifest_after_edit(
    db: Session, *, paper: Paper, actor: User
) -> Paper:
    """Recompute Phase 1 / Phase 2 manifest and SHA-256 fingerprint after an admin paper edit."""
    ordered_pqs = list(
        db.scalars(
            select(PaperQuestion)
            .options(
                joinedload(PaperQuestion.question).joinedload(Question.topic),
                joinedload(PaperQuestion.question).joinedload(Question.setter),
            )
            .where(PaperQuestion.paper_id == paper.id)
            .order_by(PaperQuestion.position.asc())
        ).all()
    )
    # Re-sequence positions cleanly 1..N
    for idx, pq in enumerate(ordered_pqs, start=1):
        pq.position = idx

    ordered_questions = [pq.question for pq in ordered_pqs]
    fp = fingerprint_service.create_paper_fingerprint(
        paper_id=paper.id,
        generated_at=paper.created_at,
        question_ids=[q.id for q in ordered_questions],
    )
    paper.manifest_json = fp.manifest_json
    paper.fingerprint_sha256 = fp.fingerprint_sha256

    if paper.batch_id is not None and paper.batch is not None:
        cfg_snap = json.loads(paper.batch.config_snapshot_json)
        diff_map = cfg_snap.get("difficulty_map", {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0})
        split_inputs = [
            fingerprint_service.PaperQuestionContentInput(
                position=pos,
                public_id=q.public_id,
                topic_id=q.topic_id,
                topic_name=q.topic.name,
                setter_username=q.setter.username,
                difficulty=q.difficulty.value,
                difficulty_value=(
                    float(q.difficulty_value)
                    if q.difficulty_value is not None
                    else float(diff_map[q.difficulty.value])
                ),
                text=q.text,
                option_a=q.option_a,
                option_b=q.option_b,
                option_c=q.option_c,
                option_d=q.option_d,
                correct_option=q.correct_option,
            )
            for pos, q in enumerate(ordered_questions, start=1)
        ]
        split_fp = fingerprint_service.build_split_paper_fingerprints(
            paper_public_id=paper.public_id,
            paper_index=paper.paper_index or 1,
            ordered_questions=split_inputs,
            config_public_id=paper.batch.config.public_id,
            seed=paper.batch.seed,
            snapshot_hash=paper.batch.snapshot_hash,
            algorithm_version=paper.batch.algorithm_version,
            generated_at=paper.created_at,
            job_public_id=paper.batch.job.public_id if paper.batch.job else "direct",
            creator_username=paper.batch.creator.username,
            duration_ms=paper.batch.duration_ms,
        )
        paper.manifest_content_json = split_fp.manifest_content_json
        paper.manifest_content_hash = split_fp.manifest_content_hash
        paper.manifest_metadata_json = split_fp.manifest_metadata_json
        paper.paper_content_json = split_fp.paper_content_json
        paper.paper_content_hash = split_fp.paper_content_hash
    db.flush()
    return paper


# --- Step-Up Admin Paper-Edit Operations (Insert / Edit / Delete) ---


def admin_insert_question_in_paper(
    db: Session,
    *,
    paper_ref: str,
    payload: QuestionCreate,
    admin: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> tuple[Paper, Question]:
    """Insert a new ADMIN_STEPUP question into a paper atomically, enforcing limits and attribution."""
    paper = resolve_paper_by_ref(db, paper_ref)
    require_valid_edit_token(
        db,
        admin=admin,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.PAPER,
        paper_id=paper.id,
    )
    _enforce_paper_add_limits(db, paper=paper, author=admin, ctx=ctx)

    topic = question_service._ensure_active_topic(db, payload.topic_id)
    norm_hash = question_service.compute_question_normalized_hash(
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
    )
    if db.scalar(select(Question.id).where(Question.normalized_hash == norm_hash)) is not None:
        raise DuplicateQuestionError("A duplicate question already exists in the question bank")

    from app.services import quarantine_service

    dup_flag_status, dup_flag_details = quarantine_service.screen_question_against_blocked(
        db,
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
        actor=admin,
    )
    if dup_flag_status == "FLAGGED":
        raise InvalidStateError(
            "Submitted content triggered a derivative near-match against a compromised question; review in Compromised Questions first"
        )

    now = utc_now()
    question = Question(
        public_id=new_uuid(),
        setter_id=admin.id,
        topic_id=topic.id,
        difficulty=payload.difficulty,
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
        correct_option=payload.correct_option,
        status=QuestionStatus.APPROVED,
        normalized_hash=norm_hash,
        reviewed_by=admin.id,
        reviewed_at=now,
        rejection_reason=None,
        author_user_id=admin.id,
        acting_session_id=ctx.session_id,
        source_ip=ctx.source_ip,
        device_fingerprint=ctx.device_fingerprint,
        created_via=CreatedVia.ADMIN_STEPUP,
        created_at=now,
        updated_at=now,
    )
    db.add(question)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateQuestionError("A duplicate question already exists in the question bank") from exc

    max_pos = int(
        db.scalar(
            select(func.max(PaperQuestion.position)).where(PaperQuestion.paper_id == paper.id)
        )
        or 0
    )
    db.add(PaperQuestion(paper_id=paper.id, question_id=question.id, position=max_pos + 1))
    db.flush()

    hist_row = record_question_edit_history(
        db,
        question_id=question.id,
        paper_id=paper.id,
        action=QuestionEditAction.INSERT,
        author_user_id=admin.id,
        acting_session_id=ctx.session_id,
        source_ip=ctx.source_ip,
        device_fingerprint=ctx.device_fingerprint,
        created_via=CreatedVia.ADMIN_STEPUP,
    )
    question_service.record_question_version_fingerprint(
        db, question=question, edit_history_id=hist_row.id
    )
    record_audit_event(
        db,
        event_type="ADMIN_PAPER_QUESTION_INSERTED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "paper_public_id": paper.public_id,
            "author_user_id": admin.id,
            "acting_session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
            "created_via": CreatedVia.ADMIN_STEPUP.value,
        },
    )
    _evaluate_and_record_anomalies(
        db,
        admin=admin,
        ctx=ctx,
        paper_ref=paper.public_id,
        action=QuestionEditAction.INSERT,
    )
    _refresh_paper_manifest_after_edit(db, paper=paper, actor=admin)
    from app.services import quarantine_service, violation_detector_service

    quarantine_service.invalidate_question_pool_cache()
    db.commit()

    violation_detector_service.detect_violations_for_paper_safe(
        paper.id, "ADMIN_STEPUP_INSERT"
    )
    refreshed_q = question_service.get_question_for_user(db, question.id, admin)
    refreshed_p = resolve_paper_by_ref(db, paper.public_id)
    return refreshed_p, refreshed_q


def admin_edit_question_in_paper(
    db: Session,
    *,
    paper_ref: str,
    question_ref: str,
    payload: QuestionUpdate,
    admin: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> tuple[Paper, Question]:
    """Edit an existing question belonging to `paper_ref` using a valid step-up token."""
    paper = resolve_paper_by_ref(db, paper_ref)
    require_valid_edit_token(
        db,
        admin=admin,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.PAPER,
        paper_id=paper.id,
    )

    pq = db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(
            PaperQuestion.paper_id == paper.id,
            (Question.public_id == question_ref.strip())
            | (Question.id == (int(question_ref) if question_ref.strip().isdigit() else -1)),
        )
    )
    if pq is None:
        raise NotFoundError("Question does not belong to this paper")

    question = db.get(Question, pq.question_id)
    assert question is not None
    if question.status in {QuestionStatus.LEAKED, QuestionStatus.LOCKED}:
        raise InvalidStateError(f"Cannot edit question in {question.status.value} state")
    if getattr(question, "security_status", QuestionSecurityStatus.ACTIVE) != QuestionSecurityStatus.ACTIVE:
        raise InvalidStateError(
            f"Cannot edit compromised question in security_status={question.security_status.value}"
        )

    question_service._ensure_active_topic(db, payload.topic_id)
    norm_hash = question_service.compute_question_normalized_hash(
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
    )
    dup = db.scalar(
        select(Question.id).where(
            Question.normalized_hash == norm_hash,
            Question.id != question.id,
        )
    )
    if dup is not None:
        raise DuplicateQuestionError("A duplicate question already exists in the question bank")

    question.topic_id = payload.topic_id
    question.difficulty = payload.difficulty
    question.text = payload.text
    question.option_a = payload.option_a
    question.option_b = payload.option_b
    question.option_c = payload.option_c
    question.option_d = payload.option_d
    question.correct_option = payload.correct_option
    question.normalized_hash = norm_hash
    question.author_user_id = admin.id
    question.acting_session_id = ctx.session_id
    question.source_ip = ctx.source_ip
    question.device_fingerprint = ctx.device_fingerprint
    question.created_via = CreatedVia.ADMIN_STEPUP
    question.updated_at = utc_now()
    db.flush()

    hist_row = record_question_edit_history(
        db,
        question_id=question.id,
        paper_id=paper.id,
        action=QuestionEditAction.EDIT,
        author_user_id=admin.id,
        acting_session_id=ctx.session_id,
        source_ip=ctx.source_ip,
        device_fingerprint=ctx.device_fingerprint,
        created_via=CreatedVia.ADMIN_STEPUP,
    )
    question_service.record_question_version_fingerprint(
        db, question=question, edit_history_id=hist_row.id
    )
    record_audit_event(
        db,
        event_type="ADMIN_PAPER_QUESTION_EDITED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "paper_public_id": paper.public_id,
            "author_user_id": admin.id,
            "acting_session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
            "created_via": CreatedVia.ADMIN_STEPUP.value,
        },
    )
    _evaluate_and_record_anomalies(
        db,
        admin=admin,
        ctx=ctx,
        paper_ref=paper.public_id,
        action=QuestionEditAction.EDIT,
    )
    _refresh_paper_manifest_after_edit(db, paper=paper, actor=admin)
    from app.services import quarantine_service, violation_detector_service

    quarantine_service.invalidate_question_pool_cache()
    db.commit()

    violation_detector_service.detect_violations_for_paper_safe(
        paper.id, "ADMIN_STEPUP_EDIT"
    )
    refreshed_q = question_service.get_question_for_user(db, question.id, admin)
    refreshed_p = resolve_paper_by_ref(db, paper.public_id)
    return refreshed_p, refreshed_q


def admin_delete_question_from_paper(
    db: Session,
    *,
    paper_ref: str,
    question_ref: str,
    admin: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> Paper:
    """Remove a question from a paper using a valid step-up token, recording DELETE attribution."""
    paper = resolve_paper_by_ref(db, paper_ref)
    require_valid_edit_token(
        db,
        admin=admin,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.PAPER,
        paper_id=paper.id,
    )
    pq = db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(
            PaperQuestion.paper_id == paper.id,
            (Question.public_id == question_ref.strip())
            | (Question.id == (int(question_ref) if question_ref.strip().isdigit() else -1)),
        )
    )
    if pq is None:
        raise NotFoundError("Question does not belong to this paper")

    question = db.get(Question, pq.question_id)
    assert question is not None
    db.delete(pq)
    db.flush()

    record_question_edit_history(
        db,
        question_id=question.id,
        paper_id=paper.id,
        action=QuestionEditAction.DELETE,
        author_user_id=admin.id,
        acting_session_id=ctx.session_id,
        source_ip=ctx.source_ip,
        device_fingerprint=ctx.device_fingerprint,
        created_via=CreatedVia.ADMIN_STEPUP,
    )
    record_audit_event(
        db,
        event_type="ADMIN_PAPER_QUESTION_REMOVED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "paper_public_id": paper.public_id,
            "author_user_id": admin.id,
            "acting_session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
            "device_fingerprint": ctx.device_fingerprint,
            "created_via": CreatedVia.ADMIN_STEPUP.value,
        },
    )
    _evaluate_and_record_anomalies(
        db,
        admin=admin,
        ctx=ctx,
        paper_ref=paper.public_id,
        action=QuestionEditAction.DELETE,
    )
    _refresh_paper_manifest_after_edit(db, paper=paper, actor=admin)
    from app.services import quarantine_service, violation_detector_service

    quarantine_service.invalidate_question_pool_cache()
    db.commit()
    violation_detector_service.detect_violations_for_paper_safe(
        paper.id, "ADMIN_STEPUP_DELETE"
    )
    return resolve_paper_by_ref(db, paper.public_id)


def list_question_edit_history(
    db: Session, *, question_public_id: str | None = None, limit: int = 50
) -> list[QuestionEditHistory]:
    stmt = (
        select(QuestionEditHistory)
        .options(
            joinedload(QuestionEditHistory.question),
            joinedload(QuestionEditHistory.paper),
            joinedload(QuestionEditHistory.author),
        )
        .order_by(QuestionEditHistory.id.desc())
        .limit(limit)
    )
    if question_public_id:
        stmt = stmt.join(Question, QuestionEditHistory.question_id == Question.id).where(
            Question.public_id == question_public_id.strip()
        )
    return list(db.scalars(stmt).unique().all())


ALERT_EVENT_TYPES = (
    "STEPUP_FAILED",
    "SUSPICIOUS_EDIT",
    "LEAK_REPORTED",
    "SETTER_QUESTIONS_LOCKED",
    "PAPER_LOCKED",
    "SETTER_LIMIT_VIOLATION_DETECTED",
    "SETTER_LIMIT_VIOLATION_CLEARED",
    "SETTER_LIMIT_VIOLATION_ACKNOWLEDGED",
    "SETTER_LIMIT_VIOLATION_FALSE_ALARM",
    "VIOLATION_DETECTOR_FAILED",
    "INVESTIGATION_CASE_OPENED",
    "INVESTIGATION_SUSPECTED_MATCH",
    "INVESTIGATION_VARIANT_MATCH",
    "MULTIPLE_LEAK_REPORTS",
    "INVESTIGATION_STATUS_CHANGED",
    "INVESTIGATION_HOOK_FAILED",
    "QUESTION_QUARANTINED",
    "QUESTION_PERMANENTLY_BLOCKED",
    "COMPROMISED_QUESTION_GENERATION_REJECTED",
    "AFFECTED_PAPER_IDENTIFIED",
    "QUESTION_DERIVATIVE_FLAGGED",
    "RECOVERY_CASE_CREATED",
    "RECOVERY_REGENERATION_FAILED",
    "RECOVERY_COMPLETED",
)


def _parse_alert_date_bound(raw: str | None, *, end_of_day: bool) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        if len(cleaned) == 10:
            parsed_date = date.fromisoformat(cleaned)
            if end_of_day:
                return datetime(
                    parsed_date.year, parsed_date.month, parsed_date.day, 23, 59, 59, 999999,
                    tzinfo=timezone.utc,
                )
            return datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError as exc:
        raise FieldValidationError("date", f"Invalid ISO date filter: {cleaned}") from exc


def list_security_alerts(
    db: Session,
    *,
    limit: int = 200,
    include_acknowledged: bool = False,
    event_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, object]]:
    """Query security & leak-investigation alert events without mutating immutable audit logs."""
    stmt = (
        select(AuditLog, AlertAcknowledgement)
        .outerjoin(AlertAcknowledgement, AlertAcknowledgement.audit_log_id == AuditLog.id)
        .where(AuditLog.event_type.in_(ALERT_EVENT_TYPES))
    )
    if not include_acknowledged:
        stmt = stmt.where(AlertAcknowledgement.id.is_(None))
    if event_type and event_type.strip():
        stmt = stmt.where(AuditLog.event_type == event_type.strip())
    start_dt = _parse_alert_date_bound(date_from, end_of_day=False)
    end_dt = _parse_alert_date_bound(date_to, end_of_day=True)
    if start_dt is not None:
        stmt = stmt.where(AuditLog.created_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(AuditLog.created_at <= end_dt)

    pairs = list(db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit)).all())

    # Build lightweight read-only correlation maps so sibling events from the same leak report
    # & paper (e.g. PAPER_LOCKED, SETTER_QUESTIONS_LOCKED, LEAK_REPORTED, INVESTIGATION_CASE_OPENED)
    # group cleanly into one expandable incident row.
    case_rows = list(
        db.scalars(
            select(LeakInvestigationCase).options(
                joinedload(LeakInvestigationCase.leak_report),
                joinedload(LeakInvestigationCase.primary_paper),
            )
        ).all()
    )
    case_map: dict[str, tuple[str | None, str | None]] = {
        c.public_id: (
            c.leak_report.public_id if c.leak_report else None,
            c.primary_paper.public_id if c.primary_paper else None,
        )
        for c in case_rows
    }

    report_rows = list(
        db.scalars(
            select(LeakReport).options(
                joinedload(LeakReport.question),
                joinedload(LeakReport.paper),
            )
        ).all()
    )
    report_paper_map: dict[str, str | None] = {
        r.public_id: (r.paper.public_id if r.paper else None) for r in report_rows
    }
    reports_by_q: dict[str, list[tuple[str, str | None, datetime]]] = {}
    for r in report_rows:
        if r.question is not None:
            reports_by_q.setdefault(r.question.public_id, []).append(
                (r.public_id, r.paper.public_id if r.paper else None, _ensure_utc(r.created_at))  # type: ignore[arg-type]
            )

    alerts: list[dict[str, object]] = []
    for row, ack in pairs:
        try:
            details = json.loads(row.details_json)
        except Exception:
            details = {}
        case_pub = details.get("case_public_id")
        if not case_pub and row.target_type == "INVESTIGATION_CASE":
            case_pub = row.target_ref
        paper_pub = details.get("paper_public_id")
        if not paper_pub and row.target_type == "PAPER":
            paper_pub = row.target_ref
        if not paper_pub:
            paper_list = details.get("paper_public_ids")
            if isinstance(paper_list, list) and paper_list:
                paper_pub = paper_list[0]

        report_pub = (
            details.get("leak_report_public_id")
            or details.get("report_public_id")
            or (row.target_ref if row.target_type == "LEAK_REPORT" else None)
        )
        question_pub = details.get("question_public_id") or details.get("trigger_question_public_id")

        if not report_pub and case_pub and case_pub in case_map:
            mapped_rep, mapped_paper = case_map[case_pub]
            if mapped_rep:
                report_pub = mapped_rep
            if not paper_pub and mapped_paper:
                paper_pub = mapped_paper
        if report_pub and not paper_pub and report_pub in report_paper_map:
            paper_pub = report_paper_map[report_pub]

        if not report_pub and question_pub and question_pub in reports_by_q:
            row_ts = _ensure_utc(row.created_at)
            best_rep: str | None = None
            best_diff = 15.0
            for cand_rep, cand_paper, cand_ts in reports_by_q[question_pub]:
                if paper_pub and cand_paper and cand_paper != paper_pub:
                    continue
                diff = abs((row_ts - cand_ts).total_seconds())  # type: ignore[operator]
                if diff <= best_diff:
                    best_diff = diff
                    best_rep = cand_rep
            if best_rep:
                report_pub = best_rep

        if report_pub and paper_pub:
            incident_key = f"report:{report_pub}:paper:{paper_pub}"
        elif report_pub:
            incident_key = f"report:{report_pub}"
        elif case_pub and paper_pub:
            incident_key = f"case:{case_pub}:paper:{paper_pub}"
        else:
            incident_key = f"alert:{row.event_hash}"

        alerts.append(
            {
                "alert_id": row.event_hash,
                "event_type": row.event_type,
                "reason_code": str(details.get("reason_code", row.event_type)),
                "actor_username": row.actor_username,
                "session_id": details.get("session_id"),
                "source_ip": details.get("source_ip"),
                "device_fingerprint": details.get("device_fingerprint"),
                "target_type": row.target_type,
                "target_ref": row.target_ref,
                "paper_public_id": paper_pub,
                "case_public_id": case_pub,
                "report_public_id": report_pub,
                "question_public_id": question_pub,
                "incident_key": incident_key,
                "investigation_flag": str(
                    details.get("investigation_flag", "NEEDS_INVESTIGATION")
                ),
                "created_at": row.created_at,
                "acknowledged": ack is not None,
                "acknowledged_by": ack.acknowledged_by_username if ack else None,
                "acknowledged_at": ack.acknowledged_at if ack else None,
                "acknowledgement_note": ack.note if ack else None,
            }
        )
    return alerts


def get_security_alert_counts(db: Session) -> dict[str, object]:
    """Return unacknowledged/acknowledged/total alert counts without modifying audit logs."""
    total_count = int(
        db.scalar(
            select(func.count(AuditLog.id)).where(AuditLog.event_type.in_(ALERT_EVENT_TYPES))
        )
        or 0
    )
    acknowledged_count = int(
        db.scalar(
            select(func.count(AlertAcknowledgement.id))
            .join(AuditLog, AuditLog.id == AlertAcknowledgement.audit_log_id)
            .where(AuditLog.event_type.in_(ALERT_EVENT_TYPES))
        )
        or 0
    )
    event_types = list(
        db.scalars(
            select(AuditLog.event_type)
            .where(AuditLog.event_type.in_(ALERT_EVENT_TYPES))
            .distinct()
            .order_by(AuditLog.event_type.asc())
        ).all()
    )
    return {
        "unacknowledged_count": max(0, total_count - acknowledged_count),
        "acknowledged_count": acknowledged_count,
        "total_count": total_count,
        "event_types": event_types,
    }


def acknowledge_security_alerts(
    db: Session,
    *,
    alert_ids: list[str],
    note: str | None,
    admin: User,
    ctx: SessionContext,
) -> dict[str, object]:
    """Acknowledge alert events non-destructively (audit log rows, locks, and cases stay intact)."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can acknowledge security alerts")

    cleaned_ids: list[str] = []
    seen: set[str] = set()
    for raw in alert_ids:
        item = raw.strip()
        if item and item not in seen:
            seen.add(item)
            cleaned_ids.append(item)
    if not cleaned_ids:
        raise FieldValidationError("alert_ids", "At least one alert ID is required")

    cleaned_note = " ".join(note.strip().split()) if note and note.strip() else None

    rows = list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.event_hash.in_(cleaned_ids),
                AuditLog.event_type.in_(ALERT_EVENT_TYPES),
            )
        ).all()
    )
    by_hash = {row.event_hash: row for row in rows}
    missing = [aid for aid in cleaned_ids if aid not in by_hash]
    if missing:
        raise NotFoundError(f"Security alert not found: {missing[0]}")

    existing_acks = list(
        db.scalars(
            select(AlertAcknowledgement).where(
                AlertAcknowledgement.audit_log_id.in_([r.id for r in rows])
            )
        ).all()
    )
    ack_by_log_id = {a.audit_log_id: a for a in existing_acks}

    now = utc_now()
    acknowledged_count = 0
    already_acknowledged_count = 0
    results: list[dict[str, object]] = []

    for aid in cleaned_ids:
        row = by_hash[aid]
        existing = ack_by_log_id.get(row.id)
        if existing is not None:
            already_acknowledged_count += 1
            results.append(
                {
                    "alert_id": aid,
                    "acknowledged": True,
                    "already_acknowledged": True,
                    "acknowledged_by": existing.acknowledged_by_username,
                    "acknowledged_at": existing.acknowledged_at,
                    "note": existing.note,
                }
            )
            continue

        ack = AlertAcknowledgement(
            public_id=new_uuid(),
            audit_log_id=row.id,
            audit_event_hash=row.event_hash,
            acknowledged_by_user_id=admin.id,
            acknowledged_by_username=admin.username,
            note=cleaned_note,
            acknowledged_at=now,
        )
        db.add(ack)
        record_audit_event(
            db,
            event_type="ALERT_ACKNOWLEDGED",
            actor_user_id=admin.id,
            actor_username=admin.username,
            target_type="SECURITY_ALERT",
            target_ref=row.event_hash,
            details={
                "original_event_type": row.event_type,
                "note": cleaned_note,
                "session_id": ctx.session_id,
                "source_ip": ctx.source_ip,
            },
        )
        acknowledged_count += 1
        results.append(
            {
                "alert_id": aid,
                "acknowledged": True,
                "already_acknowledged": False,
                "acknowledged_by": admin.username,
                "acknowledged_at": now,
                "note": cleaned_note,
            }
        )

    db.commit()
    return {
        "acknowledged_count": acknowledged_count,
        "already_acknowledged_count": already_acknowledged_count,
        "results": results,
    }
