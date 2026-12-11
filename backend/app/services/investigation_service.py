"""ExamShield Leak Detection, Question Provenance, Encrypted Evidence Vault, and Investigation Workflow."""

from __future__ import annotations

import base64
import binascii
from collections import Counter
from datetime import datetime, timedelta
from difflib import SequenceMatcher
import hashlib
import json
import logging
from pathlib import Path
import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.core.permissions import SessionContext
from app.models import (
    AssignmentRelease,
    AuditLog,
    CandidateVariant,
    CentreExamAssignment,
    EvidenceType,
    ExamCandidate,
    ExamPackage,
    InvestigationConfidence,
    InvestigationRateCounter,
    InvestigationStatus,
    LeakInvestigationCase,
    LeakInvestigationEvidence,
    LeakInvestigationMatch,
    LeakInvestigationNote,
    LeakInvestigationStatusHistory,
    LeakReport,
    LeakReportSource,
    PackageDownload,
    Paper,
    PaperDistribution,
    PaperQuestion,
    Question,
    QuestionEditAction,
    QuestionEditHistory,
    QuestionVersionFingerprint,
    StepupScopeType,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.security.audit import record_audit_event
from app.security.envelope import seal_blob_with_hkdf_key, unwrap_blob_with_hkdf_key
from app.services import question_service, stepup_service
from app.services.exceptions import (
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RateLimitError,
)

logger = logging.getLogger(__name__)

EVIDENCE_HKDF_INFO = b"sentinel-leak-investigation-evidence-v1"

ALLOWED_INVESTIGATION_TRANSITIONS: dict[InvestigationStatus, set[InvestigationStatus]] = {
    InvestigationStatus.NEW: {
        InvestigationStatus.UNDER_INVESTIGATION,
        InvestigationStatus.FALSE_ALARM,
    },
    InvestigationStatus.NEEDS_INVESTIGATION: {
        InvestigationStatus.UNDER_INVESTIGATION,
        InvestigationStatus.FALSE_ALARM,
    },
    InvestigationStatus.UNDER_INVESTIGATION: {
        InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED,
        InvestigationStatus.INSUFFICIENT_EVIDENCE,
        InvestigationStatus.FALSE_ALARM,
    },
    InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED: {
        InvestigationStatus.RESOLVED,
        InvestigationStatus.UNDER_INVESTIGATION,
    },
    InvestigationStatus.INSUFFICIENT_EVIDENCE: {
        InvestigationStatus.RESOLVED,
        InvestigationStatus.UNDER_INVESTIGATION,
    },
    # Terminal states may reopen strictly to UNDER_INVESTIGATION with a written reason
    InvestigationStatus.FALSE_ALARM: {InvestigationStatus.UNDER_INVESTIGATION},
    InvestigationStatus.RESOLVED: {InvestigationStatus.UNDER_INVESTIGATION},
}

REASON_REQUIRED_TARGETS = {
    InvestigationStatus.FALSE_ALARM,
    InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED,
    InvestigationStatus.INSUFFICIENT_EVIDENCE,
    InvestigationStatus.RESOLVED,
}

STEPUP_REQUIRED_TARGETS = {
    InvestigationStatus.FALSE_ALARM,
    InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED,
    InvestigationStatus.RESOLVED,
}


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    from datetime import timezone

    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _generate_case_reference() -> str:
    now = utc_now()
    suffix = new_uuid().split("-")[0].upper()
    return f"CASE-{now.year}-{suffix}"


# --- Rate Limiting ---


def _check_and_increment_rate_limit(
    db: Session, *, scope_type: str, scope_key: str
) -> None:
    settings = get_settings()
    now = utc_now()
    counter = db.scalar(
        select(InvestigationRateCounter).where(
            InvestigationRateCounter.scope_type == scope_type,
            InvestigationRateCounter.scope_key == scope_key,
        )
    )
    window = timedelta(seconds=settings.investigation_window_seconds)
    if counter is None:
        db.add(
            InvestigationRateCounter(
                scope_type=scope_type,
                scope_key=scope_key,
                attempt_count=1,
                window_started_at=now,
            )
        )
        db.flush()
        return

    started = _ensure_utc(counter.window_started_at) or now
    if now - started > window:
        counter.attempt_count = 1
        counter.window_started_at = now
        db.flush()
        return

    if counter.attempt_count >= settings.investigation_max_per_window:
        retry = int((started + window - now).total_seconds()) + 1
        raise RateLimitError(
            "Investigation request rate limit exceeded; retry after cooldown",
            retry_after_seconds=max(1, retry),
        )
    counter.attempt_count += 1
    db.flush()


# --- Matching Helpers (Pure / Framework-Independent) ---


def normalize_for_near_match(text: str) -> str:
    """NFKC, lowercase, strip punctuation cleanly (for near-match only), collapse whitespace."""
    nfkc = unicodedata.normalize("NFKC", text).lower()
    no_punct = re.sub(r"[^\w\s]|_", " ", nfkc)
    return " ".join(no_punct.split())


def compute_near_char_score(submitted: str, target: str) -> float:
    a = normalize_for_near_match(submitted)
    b = normalize_for_near_match(target)
    if not a or not b:
        return 0.0
    return round(SequenceMatcher(None, a, b).ratio(), 4)


def compute_near_token_set_score(submitted: str, target: str) -> float:
    """Order-invariant token similarity handling reordered sentences or clauses."""
    a_tokens = normalize_for_near_match(submitted).split()
    b_tokens = normalize_for_near_match(target).split()
    if not a_tokens or not b_tokens:
        return 0.0
    inter = sum((Counter(a_tokens) & Counter(b_tokens)).values())
    multiset_dice = (2.0 * inter) / (len(a_tokens) + len(b_tokens))
    sorted_seq = SequenceMatcher(
        None, " ".join(sorted(a_tokens)), " ".join(sorted(b_tokens))
    ).ratio()
    return round(max(multiset_dice, sorted_seq), 4)


def compute_near_option_score(
    submitted_options: list[str], target_options: tuple[str, str, str, str]
) -> float:
    """Best-pairing average option similarity handling small option modifications and reordering."""
    if not submitted_options:
        return 0.0
    sub_norm = [normalize_for_near_match(o) for o in submitted_options if o.strip()]
    tgt_norm = [normalize_for_near_match(o) for o in target_options]
    if not sub_norm:
        return 0.0

    # Greedy best match without reusing the same target option
    remaining = list(range(len(tgt_norm)))
    total = 0.0
    for s in sub_norm:
        best_idx = -1
        best_ratio = -1.0
        for idx in remaining:
            r = SequenceMatcher(None, s, tgt_norm[idx]).ratio()
            if r > best_ratio:
                best_ratio = r
                best_idx = idx
        if best_idx >= 0:
            remaining.remove(best_idx)
            total += max(0.0, best_ratio)
    return round(total / len(sub_norm), 4)


def infer_submitted_option_order(
    submitted_options: list[str],
    target_options: dict[str, str],
) -> list[str] | None:
    """Map 4 submitted option strings back to original A..D keys to reconstruct shown order."""
    if len(submitted_options) != 4:
        return None
    sub_norm = [normalize_for_near_match(o) for o in submitted_options]
    tgt_norm = {k: normalize_for_near_match(v) for k, v in target_options.items()}

    # Build all (score, sub_idx, orig_key) candidates and take best bijective assignment >= 0.55
    scored: list[tuple[float, int, str]] = []
    for s_idx, s_val in enumerate(sub_norm):
        for k, t_val in tgt_norm.items():
            ratio = SequenceMatcher(None, s_val, t_val).ratio()
            scored.append((ratio, s_idx, k))
    scored.sort(key=lambda x: x[0], reverse=True)

    assigned_keys: dict[int, str] = {}
    used_keys: set[str] = set()
    for ratio, s_idx, k in scored:
        if s_idx in assigned_keys or k in used_keys:
            continue
        if ratio < 0.55:
            continue
        assigned_keys[s_idx] = k
        used_keys.add(k)
        if len(assigned_keys) == 4:
            break

    if len(assigned_keys) != 4:
        return None
    return [assigned_keys[i] for i in range(4)]


# --- Encrypted Evidence Vault ---


def _validate_client_filename_no_traversal(raw_filename: str | None) -> str:
    if not raw_filename or not raw_filename.strip():
        raise FieldValidationError("filename", "Filename is required for file uploads")
    cleaned = raw_filename.strip()
    if "\x00" in cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        raise FieldValidationError("filename", "Invalid filename or path traversal detected")
    return cleaned


def _validate_evidence_file(
    *, evidence_type: EvidenceType, filename: str, raw_bytes: bytes, max_bytes: int
) -> str:
    if len(raw_bytes) == 0:
        raise FieldValidationError("content_b64", "Uploaded evidence file is empty")
    if len(raw_bytes) > max_bytes:
        raise FieldValidationError(
            "content_b64", f"Evidence exceeds maximum allowed size of {max_bytes} bytes"
        )

    ext = Path(filename).suffix.lower()
    if evidence_type == EvidenceType.SCREENSHOT:
        if ext not in {".png", ".jpg", ".jpeg"}:
            raise FieldValidationError("filename", "Screenshot must be .png or .jpg/.jpeg")
        if ext == ".png":
            if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                raise FieldValidationError("content_b64", "Invalid PNG magic bytes")
            return "image/png"
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise FieldValidationError("content_b64", "Invalid JPEG magic bytes")
        return "image/jpeg"

    if evidence_type == EvidenceType.DOCUMENT:
        if ext not in {".pdf", ".txt"}:
            raise FieldValidationError("filename", "Document must be .pdf or .txt")
        if ext == ".pdf":
            if not raw_bytes.startswith(b"%PDF-"):
                raise FieldValidationError("content_b64", "Invalid PDF magic bytes")
            return "application/pdf"
        if b"\x00" in raw_bytes:
            raise FieldValidationError("content_b64", "Text document contains binary NUL bytes")
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FieldValidationError("content_b64", "Text document must be valid UTF-8") from exc
        return "text/plain"

    raise FieldValidationError("evidence_type", "Unsupported binary upload type")


def _seal_evidence_to_disk(
    *, case_public_id: str, evidence_public_id: str, raw_bytes: bytes
) -> str:
    settings = get_settings()
    base_dir = Path(settings.evidence_storage_dir).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    server_filename = f"{new_uuid()}.enc"
    target_path = (base_dir / server_filename).resolve()
    if not target_path.is_relative_to(base_dir):
        raise FieldValidationError("filename", "Resolved evidence storage path invalid")

    sealed = seal_blob_with_hkdf_key(
        base_secret=settings.jwt_secret_key.encode("utf-8"),
        plaintext_bytes=raw_bytes,
        aad_bytes=f"evidence:{case_public_id}:{evidence_public_id}".encode("utf-8"),
        hkdf_info=EVIDENCE_HKDF_INFO,
        recipient_key_ref="evidence-vault-hkdf-v1",
    )
    envelope_json = json.dumps(
        {
            "wrapped_dek_b64": sealed.wrapped_dek_b64,
            "wrap_nonce_b64": sealed.wrap_nonce_b64,
            "payload_nonce_b64": sealed.payload_nonce_b64,
            "ciphertext_b64": sealed.ciphertext_b64,
            "recipient_key_ref": sealed.recipient_key_ref,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    target_path.write_text(envelope_json, encoding="utf-8")
    return server_filename


def _unseal_evidence_from_disk(
    *, case_public_id: str, evidence_public_id: str, storage_rel_path: str
) -> bytes:
    settings = get_settings()
    base_dir = Path(settings.evidence_storage_dir).resolve()
    target_path = (base_dir / storage_rel_path).resolve()
    if not target_path.is_relative_to(base_dir) or not target_path.is_file():
        raise NotFoundError("Evidence artifact not found in encrypted store")
    blob = json.loads(target_path.read_text(encoding="utf-8"))
    plain_buf = unwrap_blob_with_hkdf_key(
        base_secret=settings.jwt_secret_key.encode("utf-8"),
        wrapped_dek_b64=blob["wrapped_dek_b64"],
        wrap_nonce_b64=blob["wrap_nonce_b64"],
        payload_nonce_b64=blob["payload_nonce_b64"],
        ciphertext_b64=blob["ciphertext_b64"],
        aad_bytes=f"evidence:{case_public_id}:{evidence_public_id}".encode("utf-8"),
        hkdf_info=EVIDENCE_HKDF_INFO,
    )
    try:
        return bytes(plain_buf)
    finally:
        for i in range(len(plain_buf)):
            plain_buf[i] = 0


def _store_suspected_text_evidence(
    db: Session,
    *,
    case: LeakInvestigationCase,
    suspected_text: str,
    suspected_options: list[str],
    actor: User,
) -> LeakInvestigationEvidence:
    """Persist suspected leaked text solely as AES-256-GCM encrypted evidence (never in match tables/logs)."""
    ev_pub = new_uuid()
    payload = {"suspected_text": suspected_text}
    if suspected_options:
        payload["suspected_options"] = suspected_options  # type: ignore[assignment]
    raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    storage_rel = _seal_evidence_to_disk(
        case_public_id=case.public_id,
        evidence_public_id=ev_pub,
        raw_bytes=raw_bytes,
    )
    ev = LeakInvestigationEvidence(
        public_id=ev_pub,
        case_id=case.id,
        evidence_type=EvidenceType.SUSPECTED_TEXT,
        title="Submitted Suspected Leaked Content",
        original_filename="suspected_submission.json",
        storage_rel_path=storage_rel,
        mime_type="application/json",
        size_bytes=len(raw_bytes),
        sha256_hex=sha256_hex,
        external_url=None,
        uploaded_by=actor.id,
        created_at=utc_now(),
    )
    db.add(ev)
    db.flush()
    record_audit_event(
        db,
        event_type="INVESTIGATION_EVIDENCE_UPLOADED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "evidence_public_id": ev.public_id,
            "evidence_type": EvidenceType.SUSPECTED_TEXT.value,
            "sha256_hex": sha256_hex,
            "size_bytes": len(raw_bytes),
        },
    )
    return ev


def add_case_evidence(
    db: Session,
    *,
    case_public_id: str,
    evidence_type: EvidenceType,
    title: str,
    filename: str | None,
    content_b64: str | None,
    text_content: str | None,
    external_url: str | None,
    actor: User,
) -> LeakInvestigationEvidence:
    """Validate, encrypt at rest, hash, and append investigation evidence."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can upload investigation evidence")
    _check_and_increment_rate_limit(
        db, scope_type="UPLOAD", scope_key=actor.username
    )
    case = _get_case_by_public_id(db, case_public_id)

    settings = get_settings()
    ev_pub = new_uuid()
    orig_name: str | None = None
    storage_rel: str | None = None
    mime_type: str | None = None
    size_bytes = 0
    sha256_hex = ""
    stored_url: str | None = None

    if evidence_type in {EvidenceType.SCREENSHOT, EvidenceType.DOCUMENT}:
        orig_name = _validate_client_filename_no_traversal(filename)
        if not content_b64 or not content_b64.strip():
            raise FieldValidationError("content_b64", "File content is required")
        try:
            raw_bytes = base64.b64decode(content_b64.strip(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise FieldValidationError("content_b64", "Malformed base64 file content") from exc
        mime_type = _validate_evidence_file(
            evidence_type=evidence_type,
            filename=orig_name,
            raw_bytes=raw_bytes,
            max_bytes=settings.evidence_max_bytes,
        )
        size_bytes = len(raw_bytes)
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        storage_rel = _seal_evidence_to_disk(
            case_public_id=case.public_id,
            evidence_public_id=ev_pub,
            raw_bytes=raw_bytes,
        )
    elif evidence_type in {EvidenceType.SUSPECTED_TEXT, EvidenceType.NOTE}:
        cleaned_txt = (text_content or "").strip()
        if len(cleaned_txt) < 3:
            raise FieldValidationError("text_content", "Text evidence requires at least 3 characters")
        raw_bytes = cleaned_txt.encode("utf-8")
        if len(raw_bytes) > settings.evidence_max_bytes:
            raise FieldValidationError("text_content", "Text evidence exceeds size limit")
        orig_name = f"{evidence_type.value.lower()}.txt"
        mime_type = "text/plain"
        size_bytes = len(raw_bytes)
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        storage_rel = _seal_evidence_to_disk(
            case_public_id=case.public_id,
            evidence_public_id=ev_pub,
            raw_bytes=raw_bytes,
        )
    elif evidence_type == EvidenceType.EXTERNAL_REFERENCE:
        cleaned_url = (external_url or "").strip()
        if not (cleaned_url.startswith("https://") or cleaned_url.startswith("http://")):
            raise FieldValidationError("external_url", "External reference URL must start with http:// or https://")
        stored_url = cleaned_url
        size_bytes = len(cleaned_url.encode("utf-8"))
        sha256_hex = hashlib.sha256(cleaned_url.encode("utf-8")).hexdigest()

    ev = LeakInvestigationEvidence(
        public_id=ev_pub,
        case_id=case.id,
        evidence_type=evidence_type,
        title=title,
        original_filename=orig_name,
        storage_rel_path=storage_rel,
        mime_type=mime_type,
        size_bytes=size_bytes,
        sha256_hex=sha256_hex,
        external_url=stored_url,
        uploaded_by=actor.id,
        created_at=utc_now(),
    )
    db.add(ev)
    db.flush()

    record_audit_event(
        db,
        event_type="INVESTIGATION_EVIDENCE_UPLOADED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "evidence_public_id": ev.public_id,
            "evidence_type": evidence_type.value,
            "sha256_hex": sha256_hex,
            "size_bytes": size_bytes,
        },
    )
    db.commit()
    return db.scalar(
        select(LeakInvestigationEvidence)
        .options(joinedload(LeakInvestigationEvidence.uploader))
        .where(LeakInvestigationEvidence.id == ev.id)
    )  # type: ignore[return-value]


def download_case_evidence(
    db: Session,
    *,
    case_public_id: str,
    evidence_public_id: str,
    actor: User,
) -> tuple[bytes, str, str]:
    """Authenticated Admin-only evidence download with IDOR check, integrity verification, and audit."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can download investigation evidence")
    case = _get_case_by_public_id(db, case_public_id)
    ev = db.scalar(
        select(LeakInvestigationEvidence).where(
            LeakInvestigationEvidence.public_id == evidence_public_id,
            LeakInvestigationEvidence.case_id == case.id,
        )
    )
    if ev is None:
        raise NotFoundError("Evidence item not found for this investigation case")

    if ev.evidence_type == EvidenceType.EXTERNAL_REFERENCE:
        raw_bytes = (ev.external_url or "").encode("utf-8")
        mime = "text/plain; charset=utf-8"
        dl_name = f"external-reference-{ev.public_id[:8]}.txt"
    else:
        if not ev.storage_rel_path:
            raise NotFoundError("Evidence artifact storage reference missing")
        raw_bytes = _unseal_evidence_from_disk(
            case_public_id=case.public_id,
            evidence_public_id=ev.public_id,
            storage_rel_path=ev.storage_rel_path,
        )
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != ev.sha256_hex:
            raise InvalidStateError("Evidence integrity check failed (SHA-256 mismatch)")
        mime = ev.mime_type or "application/octet-stream"
        dl_name = Path(ev.original_filename or f"evidence-{ev.public_id[:8]}.bin").name

    record_audit_event(
        db,
        event_type="INVESTIGATION_EVIDENCE_ACCESSED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "evidence_public_id": ev.public_id,
            "sha256_hex": ev.sha256_hex,
        },
        commit=True,
    )
    return raw_bytes, mime, dl_name


# --- Share-Tripwire Post-Lock Hook ---


def create_case_for_leak_report_safe(report_id: int) -> str | None:
    """Post-lock hook creating/linking one investigation case + open recovery cases without duplicates."""
    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            existing = db.scalar(
                select(LeakInvestigationCase).where(
                    LeakInvestigationCase.leak_report_id == report_id
                )
            )
            report = db.scalar(
                select(LeakReport)
                .options(joinedload(LeakReport.question), joinedload(LeakReport.paper))
                .where(LeakReport.id == report_id)
            )
            if report is None:
                return None

            if existing is None:
                incident_stmt = select(LeakInvestigationCase).where(
                    LeakInvestigationCase.primary_question_id == report.question_id,
                    LeakInvestigationCase.status.notin_(
                        (InvestigationStatus.RESOLVED, InvestigationStatus.FALSE_ALARM)
                    ),
                )
                if report.paper_id is not None:
                    incident_stmt = incident_stmt.where(
                        (LeakInvestigationCase.primary_paper_id == report.paper_id)
                        | LeakInvestigationCase.primary_paper_id.is_(None)
                    )
                existing = db.scalar(
                    incident_stmt.order_by(LeakInvestigationCase.id.asc()).limit(1)
                )

            now = utc_now()
            if existing is not None:
                if existing.primary_paper_id is None and report.paper_id is not None:
                    existing.primary_paper_id = report.paper_id
                if (
                    report.source == LeakReportSource.CANDIDATE_CLICK
                    and existing.status == InvestigationStatus.NEW
                ):
                    existing.status = InvestigationStatus.NEEDS_INVESTIGATION
                    existing.updated_at = now
                record_audit_event(
                    db,
                    event_type="INVESTIGATION_CASE_LINKED",
                    actor_user_id=report.reporter_user_id,
                    actor_username=report.reporter_username,
                    target_type="INVESTIGATION_CASE",
                    target_ref=existing.public_id,
                    details={
                        "case_public_id": existing.public_id,
                        "case_reference": existing.case_reference,
                        "leak_report_public_id": report.public_id,
                        "question_public_id": report.question.public_id,
                        "paper_public_id": report.paper.public_id if report.paper else None,
                        "investigation_flag": "NEEDS_INVESTIGATION",
                    },
                )
                from app.services import recovery_service

                recovery_service.create_recovery_cases_for_leak_lock(
                    db, report=report, investigation=existing
                )
                db.commit()
                return existing.public_id

            init_status = (
                InvestigationStatus.NEEDS_INVESTIGATION
                if report.source == LeakReportSource.CANDIDATE_CLICK
                else InvestigationStatus.NEW
            )
            case = LeakInvestigationCase(
                public_id=new_uuid(),
                case_reference=_generate_case_reference(),
                leak_report_id=report.id,
                primary_question_id=report.question_id,
                primary_paper_id=report.paper_id,
                status=init_status,
                opened_via="SHARE_TRIPWIRE",
                opened_by=report.reporter_user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(case)
            try:
                db.flush()
            except Exception:
                db.rollback()
                again = db.scalar(
                    select(LeakInvestigationCase).where(
                        LeakInvestigationCase.leak_report_id == report_id
                    )
                )
                return again.public_id if again else None

            db.add(
                LeakInvestigationStatusHistory(
                    public_id=new_uuid(),
                    case_id=case.id,
                    from_status=None,
                    to_status=init_status,
                    reason="Opened automatically from Share-Tripwire / setter-scoped leak report (needs investigation)",
                    changed_by=report.reporter_user_id,
                    changed_at=now,
                )
            )
            record_audit_event(
                db,
                event_type="INVESTIGATION_CASE_OPENED",
                actor_user_id=report.reporter_user_id,
                actor_username=report.reporter_username,
                target_type="INVESTIGATION_CASE",
                target_ref=case.public_id,
                details={
                    "case_public_id": case.public_id,
                    "case_reference": case.case_reference,
                    "leak_report_public_id": report.public_id,
                    "question_public_id": report.question.public_id,
                    "paper_public_id": report.paper.public_id if report.paper else None,
                    "initial_status": init_status.value,
                    "source": report.source.value,
                    "investigation_flag": "NEEDS_INVESTIGATION",
                },
            )
            report_count_for_q = int(
                db.scalar(
                    select(func.count())
                    .select_from(LeakReport)
                    .where(LeakReport.question_id == report.question_id)
                )
                or 0
            )
            if report_count_for_q > 1:
                record_audit_event(
                    db,
                    event_type="MULTIPLE_LEAK_REPORTS",
                    actor_user_id=report.reporter_user_id,
                    actor_username=report.reporter_username,
                    target_type="INVESTIGATION_CASE",
                    target_ref=case.public_id,
                    details={
                        "case_public_id": case.public_id,
                        "question_public_id": report.question.public_id,
                        "report_count": report_count_for_q,
                        "reason_code": "MULTIPLE_LEAK_REPORTS",
                        "investigation_flag": "NEEDS_INVESTIGATION",
                    },
                )
            from app.services import recovery_service

            recovery_service.create_recovery_cases_for_leak_lock(
                db, report=report, investigation=case
            )
            db.commit()
            return case.public_id
    except Exception as exc:
        logger.exception("Post-lock investigation case creation failed for report_id=%s", report_id)
        try:
            session_factory = get_session_factory()
            with session_factory() as err_db:
                record_audit_event(
                    err_db,
                    event_type="INVESTIGATION_HOOK_FAILED",
                    actor_user_id=None,
                    actor_username="system",
                    target_type="LEAK_REPORT",
                    target_ref=str(report_id),
                    details={
                        "reason_code": "POST_LOCK_CASE_HOOK_FAILED",
                        "error_type": type(exc).__name__,
                        "investigation_flag": "NEEDS_INVESTIGATION",
                    },
                    commit=True,
                )
        except Exception:
            pass
        return None


# --- Detection Engine (Exact, Near, Candidate-Variant) ---


def run_leak_detection(
    db: Session,
    *,
    suspected_text: str,
    suspected_options: list[str],
    question_position: int | None,
    threshold: float | None,
    case_public_id: str | None,
    open_case_if_missing: bool,
    actor: User,
) -> dict[str, object]:
    """Execute Exact + Near + Candidate-Variant detection without touching sealed packages or keys."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can run leak detection")
    _check_and_increment_rate_limit(db, scope_type="DETECT", scope_key=actor.username)

    settings = get_settings()
    used_threshold = (
        float(threshold) if threshold is not None else settings.leak_near_match_threshold
    )

    # Resolve or open investigation case first so submitted suspected text stays strictly inside encrypted evidence
    case: LeakInvestigationCase | None = None
    if case_public_id:
        case = _get_case_by_public_id(db, case_public_id)
    elif open_case_if_missing:
        now = utc_now()
        case = LeakInvestigationCase(
            public_id=new_uuid(),
            case_reference=_generate_case_reference(),
            leak_report_id=None,
            primary_question_id=None,
            primary_paper_id=None,
            status=InvestigationStatus.NEW,
            opened_via="ADMIN_SUBMISSION",
            opened_by=actor.id,
            created_at=now,
            updated_at=now,
        )
        db.add(case)
        db.flush()
        db.add(
            LeakInvestigationStatusHistory(
                public_id=new_uuid(),
                case_id=case.id,
                from_status=None,
                to_status=InvestigationStatus.NEW,
                reason="Opened from Admin suspected-leak submission",
                changed_by=actor.id,
                changed_at=now,
            )
        )
        record_audit_event(
            db,
            event_type="INVESTIGATION_CASE_OPENED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="INVESTIGATION_CASE",
            target_ref=case.public_id,
            details={
                "case_public_id": case.public_id,
                "case_reference": case.case_reference,
                "opened_via": "ADMIN_SUBMISSION",
            },
        )

    evidence_rec: LeakInvestigationEvidence | None = None
    if case is not None:
        evidence_rec = _store_suspected_text_evidence(
            db,
            case=case,
            suspected_text=suspected_text,
            suspected_options=suspected_options,
            actor=actor,
        )

    # 1A: Exact NFKC + SHA-256 against saved QuestionVersionFingerprint records ONLY
    exact_text_hash = question_service.compute_exact_text_sha256(suspected_text)
    exact_full_hash: str | None = None
    if len(suspected_options) == 4:
        exact_full_hash = question_service.compute_exact_full_sha256(
            text=suspected_text,
            option_a=suspected_options[0],
            option_b=suspected_options[1],
            option_c=suspected_options[2],
            option_d=suspected_options[3],
        )

    fp_rows = list(
        db.scalars(
            select(QuestionVersionFingerprint)
            .where(
                (QuestionVersionFingerprint.normalized_text_sha256 == exact_text_hash)
                | (
                    QuestionVersionFingerprint.normalized_full_sha256 == exact_full_hash
                    if exact_full_hash
                    else False
                )
            )
            .order_by(
                QuestionVersionFingerprint.question_id.asc(),
                QuestionVersionFingerprint.version_number.desc(),
            )
        ).all()
    )
    best_fp_by_qid: dict[int, QuestionVersionFingerprint] = {}
    for fp in fp_rows:
        if fp.question_id not in best_fp_by_qid:
            best_fp_by_qid[fp.question_id] = fp

    # Inspect all questions in memory (never mutating Question rows)
    all_questions = list(
        db.scalars(
            select(Question)
            .options(joinedload(Question.topic))
            .order_by(Question.id.asc())
        ).all()
    )

    # Count questions with NO version fingerprint rows at all (pre-feature legacy saves)
    fingerprinted_qids = set(
        db.scalars(select(QuestionVersionFingerprint.question_id).distinct()).all()
    )
    unfingerprinted_legacy_count = sum(
        1 for q in all_questions if q.id not in fingerprinted_qids
    )

    latest_fp_by_qid: dict[int, QuestionVersionFingerprint] = {}
    for fp in db.scalars(
        select(QuestionVersionFingerprint).order_by(
            QuestionVersionFingerprint.question_id.asc(),
            QuestionVersionFingerprint.version_number.desc(),
        )
    ).all():
        if fp.question_id not in latest_fp_by_qid:
            latest_fp_by_qid[fp.question_id] = fp

    # Preload paper associations per question
    pqs = db.execute(
        select(PaperQuestion.question_id, Paper.id, Paper.public_id)
        .join(Paper, PaperQuestion.paper_id == Paper.id)
    ).all()
    papers_by_qid: dict[int, list[tuple[int, str]]] = {}
    for qid, pid, ppub in pqs:
        papers_by_qid.setdefault(int(qid), []).append((int(pid), str(ppub)))

    candidates_list: list[tuple[Question, str, float, QuestionVersionFingerprint | None]] = []

    for q in all_questions:
        if q.id in best_fp_by_qid:
            fp_hit = best_fp_by_qid[q.id]
            candidates_list.append((q, "EXACT_HASH", 1.0, fp_hit))
            continue

        # 1B: Near match (char, token-set, option comparison)
        char_score = compute_near_char_score(suspected_text, q.text)
        tok_score = compute_near_token_set_score(suspected_text, q.text)
        opt_score = (
            compute_near_option_score(
                suspected_options, (q.option_a, q.option_b, q.option_c, q.option_d)
            )
            if suspected_options
            else 0.0
        )
        scored_methods = [("NEAR_CHAR", char_score), ("NEAR_TOKEN_SET", tok_score)]
        if suspected_options:
            scored_methods.append(("NEAR_OPTION", opt_score))
        best_method, best_score = max(scored_methods, key=lambda item: item[1])
        if best_score >= used_threshold:
            candidates_list.append((q, best_method, best_score, latest_fp_by_qid.get(q.id)))

    # Sort descending by score
    candidates_list.sort(key=lambda item: (-item[2], item[0].id))

    if case is not None and candidates_list:
        top_q = candidates_list[0][0]
        if case.primary_question_id is None:
            case.primary_question_id = top_q.id
        if case.primary_paper_id is None and papers_by_qid.get(top_q.id):
            case.primary_paper_id = papers_by_qid[top_q.id][0][0]

    matches_out: list[dict[str, object]] = []
    now = utc_now()

    for q, method, score, fp_obj in candidates_list:
        paper_refs = [ppub for _pid, ppub in papers_by_qid.get(q.id, [])]
        paper_ids = [pid for pid, _ppub in papers_by_qid.get(q.id, [])]

        # 1C: Candidate-variant permutation match if 4 options submitted
        cand_hits: list[dict[str, object]] = []
        pool_count: int | None = None
        weak_note: str | None = None
        if len(suspected_options) == 4 and paper_ids:
            inferred_order = infer_submitted_option_order(
                suspected_options,
                {"A": q.option_a, "B": q.option_b, "C": q.option_c, "D": q.option_d},
            )
            if inferred_order is not None:
                variant_rows = list(
                    db.scalars(
                        select(CandidateVariant)
                        .join(
                            CentreExamAssignment,
                            CandidateVariant.assignment_id == CentreExamAssignment.id,
                        )
                        .options(
                            joinedload(CandidateVariant.candidate),
                            joinedload(CandidateVariant.assignment).joinedload(
                                CentreExamAssignment.centre
                            ),
                        )
                        .where(CentreExamAssignment.paper_id.in_(paper_ids))
                    )
                    .unique()
                    .all()
                )
                variants_for_q = []
                for v in variant_rows:
                    q_order = json.loads(v.question_order_json)
                    opt_orders = json.loads(v.option_orders_json)
                    if q.public_id in opt_orders:
                        variants_for_q.append((v, q_order, opt_orders))
                pool_count = len(variants_for_q)
                for v, q_order, opt_orders in variants_for_q:
                    opt_match = opt_orders.get(q.public_id) == inferred_order
                    pos_match: bool | None = None
                    if question_position is not None:
                        pos_match = (
                            0 <= (question_position - 1) < len(q_order)
                            and q_order[question_position - 1] == q.public_id
                        )
                    if opt_match and (pos_match is not False):
                        cand_hits.append(
                            {
                                "candidate_public_id": v.candidate.public_id,
                                "roll_number": v.candidate.roll_number,
                                "assignment_public_id": v.assignment.public_id,
                                "centre_code": v.assignment.centre.centre_code,
                                "label": "SUSPECTED_SOURCE",
                                "matched_question_position": pos_match,
                            }
                        )
                weak_note = (
                    f"{len(cand_hits)} of {pool_count} candidate(s) matched permutation; "
                    "option permutations have 4! = 24 possibilities and remain an investigative indicator only, never proof."
                )

                record_audit_event(
                    db,
                    event_type="VARIANT_MAPPING_INVESTIGATED",
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    target_type="QUESTION",
                    target_ref=q.public_id,
                    details={
                        "case_public_id": case.public_id if case else None,
                        "match_count": len(cand_hits),
                        "candidate_pool_count": pool_count,
                        "reason_code": "VARIANT_MAPPING_INVESTIGATED",
                    },
                )
                if cand_hits and case is not None:
                    record_audit_event(
                        db,
                        event_type="INVESTIGATION_VARIANT_MATCH",
                        actor_user_id=actor.id,
                        actor_username=actor.username,
                        target_type="INVESTIGATION_CASE",
                        target_ref=case.public_id,
                        details={
                            "case_public_id": case.public_id,
                            "question_public_id": q.public_id,
                            "match_count": len(cand_hits),
                            "candidate_pool_count": pool_count,
                            "reason_code": "CANDIDATE_VARIANT_INDICATOR",
                            "investigation_flag": "NEEDS_INVESTIGATION",
                        },
                    )

        match_pub = new_uuid()
        if case is not None:
            m_row = LeakInvestigationMatch(
                public_id=match_pub,
                case_id=case.id,
                question_id=q.id,
                version_fingerprint_id=fp_obj.id if fp_obj else None,
                match_method=method,
                similarity_score=score,
                threshold_used=used_threshold,
                candidate_match_count=len(cand_hits) if pool_count is not None else None,
                candidate_pool_count=pool_count,
                matched_candidate_refs_json=json.dumps(cand_hits) if pool_count is not None else None,
                indicator_label="SUSPECTED_SOURCE",
                created_by=actor.id,
                created_at=now,
            )
            db.add(m_row)
            if pool_count is not None and cand_hits:
                db.add(
                    LeakInvestigationMatch(
                        public_id=new_uuid(),
                        case_id=case.id,
                        question_id=q.id,
                        version_fingerprint_id=fp_obj.id if fp_obj else None,
                        match_method="VARIANT_PERMUTATION",
                        similarity_score=round(1.0 / max(1, len(cand_hits)), 4),
                        threshold_used=used_threshold,
                        candidate_match_count=len(cand_hits),
                        candidate_pool_count=pool_count,
                        matched_candidate_refs_json=json.dumps(cand_hits),
                        indicator_label="SUSPECTED_SOURCE",
                        created_by=actor.id,
                        created_at=now,
                    )
                )

        matches_out.append(
            {
                "public_id": match_pub,
                "question_public_id": q.public_id,
                "topic_name": q.topic.name,
                "difficulty": q.difficulty.value,
                "paper_public_ids": paper_refs,
                "match_method": method,
                "similarity_score": score,
                "threshold_used": used_threshold,
                "version_number": fp_obj.version_number if fp_obj else None,
                "version_fingerprint_status": "AVAILABLE" if fp_obj else "NOT AVAILABLE",
                "candidate_match_count": len(cand_hits) if pool_count is not None else None,
                "candidate_pool_count": pool_count,
                "weak_indicator_note": weak_note,
                "matched_candidates": cand_hits,
                "indicator_label": "SUSPECTED_SOURCE",
                "disclaimer": "Suspected, not proven",
                "created_at": now,
            }
        )

    if case is not None and matches_out:
        record_audit_event(
            db,
            event_type="INVESTIGATION_SUSPECTED_MATCH",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="INVESTIGATION_CASE",
            target_ref=case.public_id,
            details={
                "case_public_id": case.public_id,
                "match_count": len(matches_out),
                "top_question_public_id": matches_out[0]["question_public_id"],
                "top_method": matches_out[0]["match_method"],
                "top_score": matches_out[0]["similarity_score"],
                "reason_code": "SUSPECTED_MATCH_FOUND",
                "investigation_flag": "NEEDS_INVESTIGATION",
            },
        )

    db.commit()
    return {
        "case_public_id": case.public_id if case else "",
        "case_reference": case.case_reference if case else "",
        "threshold_used": used_threshold,
        "unfingerprinted_legacy_count": unfingerprinted_legacy_count,
        "matches": matches_out,
        "evidence_recorded_public_id": evidence_rec.public_id if evidence_rec else None,
        "disclaimer": "Detection identifies potential sources and indicator strength; it never proves guilt.",
    }


# --- Separated Question Provenance ---


def get_question_provenance(db: Session, *, question_public_id: str) -> dict[str, object]:
    """Assemble full separated provenance for a question (creator, editor, approver, packages, variants, reports)."""
    q = db.scalar(
        select(Question)
        .options(
            joinedload(Question.setter),
            joinedload(Question.author),
            joinedload(Question.reviewer),
            joinedload(Question.topic),
        )
        .where(Question.public_id == question_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")

    hist_rows = list(
        db.scalars(
            select(QuestionEditHistory)
            .options(joinedload(QuestionEditHistory.author))
            .where(QuestionEditHistory.question_id == q.id)
            .order_by(QuestionEditHistory.id.asc())
        ).all()
    )
    fps = list(
        db.scalars(
            select(QuestionVersionFingerprint)
            .where(QuestionVersionFingerprint.question_id == q.id)
            .order_by(QuestionVersionFingerprint.version_number.asc())
        ).all()
    )
    fp_by_hist_id = {fp.edit_history_id: fp for fp in fps if fp.edit_history_id is not None}

    # 1. Creator (never merged with editor/approver)
    creator_user = q.author or q.setter
    first_insert = next((h for h in hist_rows if h.action == QuestionEditAction.INSERT), None)
    creator_out = {
        "activity_type": "CREATOR",
        "username": creator_user.username if creator_user else "NOT AVAILABLE",
        "created_via": (
            first_insert.created_via.value
            if first_insert
            else (q.created_via.value if hasattr(q.created_via, "value") else "NOT AVAILABLE")
        ),
        "acting_session_id": first_insert.acting_session_id if first_insert else q.acting_session_id,
        "source_ip": first_insert.source_ip if first_insert else q.source_ip,
        "device_fingerprint": (
            first_insert.device_fingerprint if first_insert else q.device_fingerprint
        ),
        "timestamp": first_insert.created_at if first_insert else q.created_at,
        "status": "AVAILABLE" if (creator_user and (first_insert or q.author_user_id)) else "NOT AVAILABLE",
    }

    # 2. Last Editor (distinct from creator/approver)
    last_edit = next(
        (h for h in reversed(hist_rows) if h.action == QuestionEditAction.EDIT), None
    )
    last_editor_out = (
        {
            "activity_type": "LAST_EDITOR",
            "username": last_edit.author.username,
            "created_via": last_edit.created_via.value,
            "acting_session_id": last_edit.acting_session_id,
            "source_ip": last_edit.source_ip,
            "device_fingerprint": last_edit.device_fingerprint,
            "timestamp": last_edit.created_at,
            "status": "AVAILABLE",
        }
        if last_edit
        else {
            "activity_type": "LAST_EDITOR",
            "username": "NOT AVAILABLE",
            "created_via": None,
            "acting_session_id": None,
            "source_ip": None,
            "device_fingerprint": None,
            "timestamp": None,
            "status": "NOT AVAILABLE",
        }
    )

    # 3. Approver (distinct from creator/editor)
    approver_out = (
        {
            "activity_type": "APPROVER",
            "username": q.reviewer.username,
            "created_via": None,
            "acting_session_id": None,
            "source_ip": None,
            "device_fingerprint": None,
            "timestamp": q.reviewed_at,
            "status": "AVAILABLE",
        }
        if q.reviewer is not None
        else {
            "activity_type": "APPROVER",
            "username": "NOT AVAILABLE",
            "created_via": None,
            "acting_session_id": None,
            "source_ip": None,
            "device_fingerprint": None,
            "timestamp": None,
            "status": "NOT AVAILABLE",
        }
    )

    # Version history (with NFKC SHA-256 or NOT AVAILABLE for pre-feature versions)
    version_history = []
    for idx, h in enumerate(hist_rows, start=1):
        fp_row = fp_by_hist_id.get(h.id)
        version_history.append(
            {
                "version_number": fp_row.version_number if fp_row else idx,
                "action": h.action.value,
                "author_username": h.author.username,
                "created_via": h.created_via.value,
                "acting_session_id": h.acting_session_id,
                "source_ip": h.source_ip,
                "device_fingerprint": h.device_fingerprint,
                "exact_text_sha256": fp_row.normalized_text_sha256 if fp_row else "NOT AVAILABLE",
                "exact_full_sha256": fp_row.normalized_full_sha256 if fp_row else "NOT AVAILABLE",
                "timestamp": h.created_at,
            }
        )

    # Papers containing this question
    pqs = list(
        db.scalars(
            select(PaperQuestion)
            .options(joinedload(PaperQuestion.paper).joinedload(Paper.creator))
            .where(PaperQuestion.question_id == q.id)
            .order_by(PaperQuestion.paper_id.asc())
        ).all()
    )
    paper_ids = [pq.paper_id for pq in pqs]
    papers_out = [
        {
            "paper_public_id": pq.paper.public_id,
            "paper_id": pq.paper.id,
            "paper_index": pq.paper.paper_index,
            "position": pq.position,
            "leak_status": pq.paper.leak_status,
            "created_by": pq.paper.creator.username if pq.paper.creator else "NOT AVAILABLE",
            "created_at": pq.paper.created_at.isoformat(),
        }
        for pq in pqs
    ]

    # Centre assignments, Packages/Distributions, Release recipients, Candidate Variants
    assignments_out: list[dict[str, object]] = []
    packages_out: list[dict[str, object]] = []
    variants_out: list[dict[str, object]] = []

    if paper_ids:
        assignments = list(
            db.scalars(
                select(CentreExamAssignment)
                .options(
                    joinedload(CentreExamAssignment.centre),
                    joinedload(CentreExamAssignment.exam_session),
                    joinedload(CentreExamAssignment.creator),
                )
                .where(CentreExamAssignment.paper_id.in_(paper_ids))
            )
            .unique()
            .all()
        )
        assign_ids = [a.id for a in assignments]
        for a in assignments:
            assignments_out.append(
                {
                    "assignment_public_id": a.public_id,
                    "centre_code": a.centre.centre_code,
                    "centre_name": a.centre.name,
                    "session_title": a.exam_session.title,
                    "session_status": a.exam_session.status.value,
                    "assignment_status": a.status.value,
                    "authorized_by": a.creator.username,
                    "created_at": a.created_at.isoformat(),
                }
            )
        if assign_ids:
            pkgs = list(
                db.scalars(
                    select(ExamPackage)
                    .options(
                        joinedload(ExamPackage.centre),
                        joinedload(ExamPackage.creator),
                    )
                    .where(ExamPackage.assignment_id.in_(assign_ids))
                ).all()
            )
            for p in pkgs:
                dl = db.scalar(
                    select(PackageDownload).where(PackageDownload.package_id == p.id)
                )
                packages_out.append(
                    {
                        "kind": "SEP3B_PACKAGE",
                        "package_public_id": p.public_id,
                        "version": p.version,
                        "status": p.status.value,
                        "centre_code": p.centre.centre_code,
                        "created_by": p.creator.username,
                        "download_status": dl.status.value if dl else "NOT_DOWNLOADED",
                        "downloaded_by": dl.starter.username if dl and dl.starter else None,
                        "created_at": p.created_at.isoformat(),
                    }
                )
            variants = list(
                db.scalars(
                    select(CandidateVariant)
                    .options(
                        joinedload(CandidateVariant.candidate),
                        joinedload(CandidateVariant.assignment).joinedload(
                            CentreExamAssignment.centre
                        ),
                    )
                    .where(CandidateVariant.assignment_id.in_(assign_ids))
                ).all()
            )
            for v in variants:
                opt_orders = json.loads(v.option_orders_json)
                if q.public_id in opt_orders:
                    q_order = json.loads(v.question_order_json)
                    variants_out.append(
                        {
                            "activity_type": "CANDIDATE_RECIPIENT",
                            "candidate_public_id": v.candidate.public_id,
                            "roll_number": v.candidate.roll_number,
                            "centre_code": v.assignment.centre.centre_code,
                            "position": (
                                q_order.index(q.public_id) + 1
                                if q.public_id in q_order
                                else None
                            ),
                            "option_order": opt_orders[q.public_id],
                            "created_at": v.created_at.isoformat(),
                        }
                    )

        # Legacy Phase 1 PaperDistributions if any
        dists = list(
            db.scalars(
                select(PaperDistribution)
                .options(
                    joinedload(PaperDistribution.centre),
                    joinedload(PaperDistribution.creator),
                    joinedload(PaperDistribution.releaser),
                )
                .where(PaperDistribution.paper_id.in_(paper_ids))
            ).all()
        )
        for d in dists:
            packages_out.append(
                {
                    "kind": "LEGACY_DISTRIBUTION",
                    "package_public_id": d.distribution_uid,
                    "status": d.status.value,
                    "centre_code": d.centre.centre_code,
                    "created_by": d.creator.username,
                    "released_by": d.releaser.username if d.releaser else None,
                    "created_at": d.created_at.isoformat(),
                }
            )

    # Share-Tripwire reports
    leak_reports = list(
        db.scalars(
            select(LeakReport)
            .where(LeakReport.question_id == q.id)
            .order_by(LeakReport.id.desc())
        ).all()
    )
    reports_out = [
        {
            "activity_type": "SHARE_TRIPWIRE_REPORTER",
            "report_public_id": r.public_id,
            "reporter_username": r.reporter_username,
            "source": r.source.value,
            "investigation_flag": r.investigation_flag,
            "status": r.status.value,
            "created_at": r.created_at.isoformat(),
        }
        for r in leak_reports
    ]

    # Related audit events (references only, no question text)
    audit_rows = list(
        db.scalars(
            select(AuditLog)
            .where(
                (AuditLog.target_ref == q.public_id)
                | (AuditLog.details_json.contains(q.public_id))
            )
            .order_by(AuditLog.id.desc())
            .limit(40)
        ).all()
    )
    audit_out = [
        {
            "event_type": ev.event_type,
            "actor_username": ev.actor_username,
            "target_type": ev.target_type,
            "target_ref": ev.target_ref,
            "created_at": ev.created_at.isoformat(),
        }
        for ev in audit_rows
    ]

    return {
        "question_public_id": q.public_id,
        "status": q.status.value,
        "topic_name": q.topic.name,
        "difficulty": q.difficulty.value,
        "creator": creator_out,
        "last_editor": last_editor_out,
        "approver": approver_out,
        "version_history": version_history,
        "papers": papers_out,
        "centre_assignments": assignments_out,
        "packages_and_distributions": packages_out,
        "candidate_recipients": variants_out,
        "share_tripwire_reports": reports_out,
        "related_audit_events": audit_out,
    }


# --- Case Queries, Notes & Status Transitions ---


def _get_case_by_public_id(db: Session, case_public_id: str) -> LeakInvestigationCase:
    case = db.scalar(
        select(LeakInvestigationCase)
        .options(
            joinedload(LeakInvestigationCase.leak_report),
            joinedload(LeakInvestigationCase.primary_question),
            joinedload(LeakInvestigationCase.primary_paper),
            joinedload(LeakInvestigationCase.opener),
        )
        .where(LeakInvestigationCase.public_id == case_public_id.strip())
    )
    if case is None:
        raise NotFoundError("Investigation case not found")
    return case


def get_overview_stats(db: Session) -> dict[str, int]:
    cases = list(db.scalars(select(LeakInvestigationCase)).all())
    by_status = Counter(c.status for c in cases)
    affected_papers = {c.primary_paper_id for c in cases if c.primary_paper_id is not None}
    affected_questions = {c.primary_question_id for c in cases if c.primary_question_id is not None}
    return {
        "total": len(cases),
        "new_count": by_status[InvestigationStatus.NEW],
        "needs_investigation_count": by_status[InvestigationStatus.NEEDS_INVESTIGATION],
        "under_investigation_count": by_status[InvestigationStatus.UNDER_INVESTIGATION],
        "suspected_source_identified_count": by_status[
            InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED
        ],
        "insufficient_evidence_count": by_status[InvestigationStatus.INSUFFICIENT_EVIDENCE],
        "false_alarms_count": by_status[InvestigationStatus.FALSE_ALARM],
        "resolved_count": by_status[InvestigationStatus.RESOLVED],
        "affected_papers_count": len(affected_papers),
        "affected_questions_count": len(affected_questions),
    }


def _serialize_case_summary(
    db: Session, case: LeakInvestigationCase
) -> dict[str, object]:
    top_match = db.scalar(
        select(LeakInvestigationMatch)
        .where(LeakInvestigationMatch.case_id == case.id)
        .order_by(LeakInvestigationMatch.similarity_score.desc())
        .limit(1)
    )
    reporter_role: str | None = None
    if case.leak_report is not None:
        if case.leak_report.source == LeakReportSource.CANDIDATE_CLICK:
            reporter_role = "CANDIDATE"
        elif case.leak_report.source == LeakReportSource.ADMIN_MANUAL:
            reporter_role = "ADMIN"
        elif case.leak_report.reporter_user_id is not None:
            rep_u = db.get(User, case.leak_report.reporter_user_id)
            reporter_role = rep_u.role.value if rep_u else None
    return {
        "public_id": case.public_id,
        "case_reference": case.case_reference,
        "status": case.status,
        "opened_via": case.opened_via,
        "opened_by_username": case.opener.username if case.opener else None,
        "primary_question_public_id": (
            case.primary_question.public_id if case.primary_question else None
        ),
        "primary_paper_public_id": (
            case.primary_paper.public_id if case.primary_paper else None
        ),
        "paper_lock_status": (
            case.primary_paper.leak_status if case.primary_paper else None
        ),
        "reporter_username": (
            case.leak_report.reporter_username if case.leak_report else None
        ),
        "reporter_role": reporter_role,
        "report_source": (
            case.leak_report.source.value if case.leak_report else None
        ),
        "top_match_method": top_match.match_method if top_match else None,
        "top_similarity_score": top_match.similarity_score if top_match else None,
        "suspected_source": case.suspected_source,
        "confidence": case.confidence,
        "disclaimer": "Suspected, not proven",
        "created_at": case.created_at,
        "updated_at": case.updated_at,
    }


def list_cases(
    db: Session,
    *,
    status_filter: InvestigationStatus | None = None,
    question_public_id: str | None = None,
    paper_public_id: str | None = None,
    reporter: str | None = None,
    method: str | None = None,
    date_from: str | None = None,
) -> list[dict[str, object]]:
    stmt = (
        select(LeakInvestigationCase)
        .options(
            joinedload(LeakInvestigationCase.leak_report),
            joinedload(LeakInvestigationCase.primary_question),
            joinedload(LeakInvestigationCase.primary_paper),
            joinedload(LeakInvestigationCase.opener),
        )
        .order_by(LeakInvestigationCase.created_at.desc(), LeakInvestigationCase.id.desc())
    )
    if status_filter is not None:
        stmt = stmt.where(LeakInvestigationCase.status == status_filter)
    rows = list(db.scalars(stmt).unique().all())

    results: list[dict[str, object]] = []
    for c in rows:
        summary = _serialize_case_summary(db, c)
        if question_public_id and summary["primary_question_public_id"] != question_public_id.strip():
            continue
        if paper_public_id and summary["primary_paper_public_id"] != paper_public_id.strip():
            continue
        if reporter and (summary["reporter_username"] or "").lower() != reporter.strip().lower():
            continue
        if method and summary["top_match_method"] != method.strip().upper():
            continue
        if date_from and c.created_at.date().isoformat() < date_from.strip():
            continue
        results.append(summary)
    return results


def get_case_detail(db: Session, *, case_public_id: str) -> dict[str, object]:
    case = _get_case_by_public_id(db, case_public_id)
    summary = _serialize_case_summary(db, case)

    # Load matches cleanly (without exposing full question text!)
    match_rows = list(
        db.scalars(
            select(LeakInvestigationMatch)
            .options(
                joinedload(LeakInvestigationMatch.question).joinedload(Question.topic),
                joinedload(LeakInvestigationMatch.version_fingerprint),
            )
            .where(LeakInvestigationMatch.case_id == case.id)
            .order_by(LeakInvestigationMatch.similarity_score.desc())
        ).all()
    )
    qids = list({m.question_id for m in match_rows})
    papers_by_qid: dict[int, list[str]] = {}
    if qids:
        for qid, ppub in db.execute(
            select(PaperQuestion.question_id, Paper.public_id)
            .join(Paper, PaperQuestion.paper_id == Paper.id)
            .where(PaperQuestion.question_id.in_(qids))
        ).all():
            papers_by_qid.setdefault(int(qid), []).append(str(ppub))

    matches_out = []
    for m in match_rows:
        cands = (
            json.loads(m.matched_candidate_refs_json)
            if m.matched_candidate_refs_json
            else []
        )
        weak_note = (
            f"{m.candidate_match_count} of {m.candidate_pool_count} candidate(s) matched permutation; "
            "option permutations have 4! = 24 possibilities and remain an investigative indicator only, never proof."
            if m.candidate_pool_count is not None
            else None
        )
        matches_out.append(
            {
                "public_id": m.public_id,
                "question_public_id": m.question.public_id,
                "topic_name": m.question.topic.name,
                "difficulty": m.question.difficulty.value,
                "paper_public_ids": papers_by_qid.get(m.question_id, []),
                "match_method": m.match_method,
                "similarity_score": m.similarity_score,
                "threshold_used": m.threshold_used,
                "version_number": (
                    m.version_fingerprint.version_number if m.version_fingerprint else None
                ),
                "version_fingerprint_status": (
                    "AVAILABLE" if m.version_fingerprint else "NOT AVAILABLE"
                ),
                "candidate_match_count": m.candidate_match_count,
                "candidate_pool_count": m.candidate_pool_count,
                "weak_indicator_note": weak_note,
                "matched_candidates": cands,
                "indicator_label": m.indicator_label,
                "disclaimer": "Suspected, not proven",
                "created_at": m.created_at,
            }
        )

    ev_rows = list(
        db.scalars(
            select(LeakInvestigationEvidence)
            .options(joinedload(LeakInvestigationEvidence.uploader))
            .where(LeakInvestigationEvidence.case_id == case.id)
            .order_by(LeakInvestigationEvidence.id.desc())
        ).all()
    )
    ev_out = [
        {
            "public_id": e.public_id,
            "evidence_type": e.evidence_type,
            "title": e.title,
            "original_filename": e.original_filename,
            "mime_type": e.mime_type,
            "size_bytes": e.size_bytes,
            "sha256_hex": e.sha256_hex,
            "external_url": e.external_url,
            "encrypted_at_rest": bool(e.storage_rel_path),
            "uploaded_by_username": e.uploader.username,
            "created_at": e.created_at,
        }
        for e in ev_rows
    ]

    note_rows = list(
        db.scalars(
            select(LeakInvestigationNote)
            .options(joinedload(LeakInvestigationNote.author))
            .where(LeakInvestigationNote.case_id == case.id)
            .order_by(LeakInvestigationNote.id.desc())
        ).all()
    )
    notes_out = [
        {
            "public_id": n.public_id,
            "note_kind": n.note_kind,
            "body": n.body,
            "confidence": n.confidence,
            "author_username": n.author.username,
            "created_at": n.created_at,
        }
        for n in note_rows
    ]

    hist_rows = list(
        db.scalars(
            select(LeakInvestigationStatusHistory)
            .options(joinedload(LeakInvestigationStatusHistory.actor))
            .where(LeakInvestigationStatusHistory.case_id == case.id)
            .order_by(LeakInvestigationStatusHistory.id.asc())
        ).all()
    )
    hist_out = [
        {
            "public_id": h.public_id,
            "from_status": h.from_status,
            "to_status": h.to_status,
            "reason": h.reason,
            "changed_by_username": h.actor.username if h.actor else "system",
            "changed_at": h.changed_at,
        }
        for h in hist_rows
    ]

    provenance = (
        get_question_provenance(db, question_public_id=case.primary_question.public_id)
        if case.primary_question is not None
        else None
    )

    # Pull related security audit events (PAPER_LOCKED, PACKAGES_REVOKED, RELEASE_REVOKED, case events)
    target_refs = [case.public_id]
    if case.leak_report is not None:
        target_refs.append(case.leak_report.public_id)
    if case.primary_paper is not None:
        target_refs.append(case.primary_paper.public_id)
    sec_rows = list(
        db.scalars(
            select(AuditLog)
            .where(
                (AuditLog.target_ref.in_(target_refs))
                | (AuditLog.details_json.contains(case.public_id))
            )
            .order_by(AuditLog.id.desc())
            .limit(50)
        ).all()
    )
    sec_events = [
        {
            "event_type": r.event_type,
            "actor_username": r.actor_username,
            "target_type": r.target_type,
            "target_ref": r.target_ref,
            "details": json.loads(r.details_json),
            "created_at": r.created_at.isoformat(),
        }
        for r in sec_rows
    ]

    leak_report_dict = (
        {
            "public_id": case.leak_report.public_id,
            "source": case.leak_report.source.value,
            "reporter_username": case.leak_report.reporter_username,
            "investigation_flag": case.leak_report.investigation_flag,
            "status": case.leak_report.status.value,
            "reason": case.leak_report.reason,
            "created_at": case.leak_report.created_at.isoformat(),
        }
        if case.leak_report is not None
        else None
    )

    return {
        **summary,
        "leak_report": leak_report_dict,
        "matches": matches_out,
        "evidence": ev_out,
        "notes": notes_out,
        "status_history": hist_out,
        "provenance": provenance,
        "security_events": sec_events,
    }


def add_case_note(
    db: Session,
    *,
    case_public_id: str,
    note_kind: str,
    body: str,
    confidence: InvestigationConfidence | None,
    actor: User,
) -> LeakInvestigationNote:
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can add investigation notes")
    case = _get_case_by_public_id(db, case_public_id)
    note = LeakInvestigationNote(
        public_id=new_uuid(),
        case_id=case.id,
        note_kind=note_kind,
        body=body,
        confidence=confidence,
        author_id=actor.id,
        created_at=utc_now(),
    )
    db.add(note)
    if confidence is not None:
        case.confidence = confidence
    record_audit_event(
        db,
        event_type="INVESTIGATION_NOTE_ADDED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "note_kind": note_kind,
            "confidence": confidence.value if confidence else None,
        },
    )
    db.commit()
    return db.scalar(
        select(LeakInvestigationNote)
        .options(joinedload(LeakInvestigationNote.author))
        .where(LeakInvestigationNote.id == note.id)
    )  # type: ignore[return-value]


def transition_case_status(
    db: Session,
    *,
    case_public_id: str,
    target_status: InvestigationStatus,
    reason: str | None,
    confidence: InvestigationConfidence | None,
    suspected_source: str | None,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> LeakInvestigationCase:
    """Enforce status state machine, mandatory written reasons, and step-up token on protected outcomes."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can transition investigation cases")
    case = _get_case_by_public_id(db, case_public_id)
    prev = case.status

    allowed = ALLOWED_INVESTIGATION_TRANSITIONS.get(prev, set())
    if target_status not in allowed:
        raise InvalidStateError(
            f"Invalid investigation status transition: {prev.value} -> {target_status.value}"
        )

    is_reopen = prev in {InvestigationStatus.FALSE_ALARM, InvestigationStatus.RESOLVED}
    if target_status in REASON_REQUIRED_TARGETS or is_reopen:
        if not reason or len(reason.strip()) < 5:
            raise FieldValidationError(
                "reason",
                "A written reason of at least 5 characters is required for this status transition",
            )

    if target_status in STEPUP_REQUIRED_TARGETS:
        stepup_service.require_valid_edit_token(
            db,
            admin=actor,
            ctx=ctx,
            raw_token=raw_edit_token,
            expected_scope=StepupScopeType.INVESTIGATION,
            expected_target_ref=case.public_id,
            allow_investigation_or_paper_id=case.primary_paper_id,
        )

    now = utc_now()
    case.status = target_status
    if confidence is not None:
        case.confidence = confidence
    if suspected_source is not None:
        case.suspected_source = suspected_source
    case.updated_at = now

    db.add(
        LeakInvestigationStatusHistory(
            public_id=new_uuid(),
            case_id=case.id,
            from_status=prev,
            to_status=target_status,
            reason=reason,
            changed_by=actor.id,
            changed_at=now,
        )
    )
    record_audit_event(
        db,
        event_type="INVESTIGATION_STATUS_CHANGED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "from_status": prev.value,
            "to_status": target_status.value,
            "reason": reason,
            "confidence": case.confidence.value if case.confidence else None,
            "reason_code": f"CASE_{target_status.value}",
            "session_id": ctx.session_id,
            "source_ip": ctx.source_ip,
        },
    )
    db.commit()
    return _get_case_by_public_id(db, case.public_id)
