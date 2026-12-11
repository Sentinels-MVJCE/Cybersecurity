"""Stage 3B-1 domain service for encrypted exam package generation, versioning, and revocation."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import threading
from dataclasses import dataclass

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings, get_signing_settings
from app.models import (
    AssignmentStatus,
    CentreExamAssignment,
    ExamPackage,
    MasterKeyConfig,
    PackageReadinessCheck,
    PackageStatus,
    SigningKey,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import envelope, signing
from app.security.audit import record_audit_event
from app.services.exceptions import (
    FieldValidationError,
    InvalidStateError,
    NotFoundError,
)
from app.services.fingerprint_service import compute_sha256_hex, format_utc_timestamp
from app.services.package_container import (
    FORMAT_VERSION,
    canonical_json_bytes,
    encode_container,
)
from app.services.storage_service import compute_chunk_hashes, get_central_store

TERMINAL_ASSIGNMENT_STATUSES = {
    AssignmentStatus.COMPLETED,
    AssignmentStatus.CANCELLED,
    AssignmentStatus.REVOKED,
}

_assignment_locks_guard = threading.Lock()
_assignment_locks: dict[int, threading.Lock] = {}


def _get_assignment_lock(assignment_id: int) -> threading.Lock:
    with _assignment_locks_guard:
        lock = _assignment_locks.get(assignment_id)
        if lock is None:
            lock = threading.Lock()
            _assignment_locks[assignment_id] = lock
        return lock


@dataclass(frozen=True)
class PaginatedPackages:
    items: list[ExamPackage]
    total: int
    page: int
    page_size: int
    total_pages: int


def invalidate_readiness_checks(
    db: Session,
    *,
    assignment_id: int | None = None,
    package_id: int | None = None,
    reason: str,
) -> int:
    """Mark previously valid offline readiness results invalid inside the active transaction."""
    filters = [PackageReadinessCheck.is_valid.is_(True)]
    if assignment_id is not None:
        filters.append(PackageReadinessCheck.assignment_id == assignment_id)
    if package_id is not None:
        filters.append(PackageReadinessCheck.package_id == package_id)
    stmt = (
        update(PackageReadinessCheck)
        .where(*filters)
        .values(is_valid=False, invalidation_reason=reason)
    )
    res = db.execute(stmt)
    return int(res.rowcount or 0)


def _ensure_active_signing_key(db: Session, *, key_id: str, private_key_b64: str) -> SigningKey:
    pub_b64 = signing.derive_public_key_b64(private_key_b64)
    pub_sha = signing.compute_public_key_fingerprint(pub_b64)
    existing = db.scalar(select(SigningKey).where(SigningKey.key_id == key_id))
    now = utc_now()
    if existing is not None:
        if existing.public_key_b64 != pub_b64:
            raise InvalidStateError(
                f"Configured signing key_id '{key_id}' public key does not match DB registry"
            )
        if not existing.is_active:
            raise InvalidStateError(f"Signing key '{key_id}' is retired")
        return existing

    # Retire prior active signing keys on rotation inside savepoint to guard concurrent init
    try:
        with db.begin_nested():
            prior_active = list(
                db.scalars(select(SigningKey).where(SigningKey.is_active.is_(True))).all()
            )
            for old_key in prior_active:
                old_key.is_active = False
                old_key.retired_at = now

            key_row = SigningKey(
                key_id=key_id,
                algorithm=signing.SIGNING_ALGORITHM,
                public_key_b64=pub_b64,
                public_key_sha256=pub_sha,
                is_active=True,
                created_at=now,
            )
            db.add(key_row)
            db.flush()
            return key_row
    except IntegrityError as exc:
        existing = db.scalar(select(SigningKey).where(SigningKey.key_id == key_id))
        if existing is None or existing.public_key_b64 != pub_b64:
            raise InvalidStateError(
                f"Signing key registration conflict for '{key_id}'"
            ) from exc
        if not existing.is_active:
            raise InvalidStateError(f"Signing key '{key_id}' is retired") from exc
        return existing


def _verify_assignment_source_snapshots(
    assignment: CentreExamAssignment,
) -> tuple[bool, str, str, str | None]:
    paper = assignment.paper
    if not paper.paper_content_json or not (
        paper.manifest_content_json or paper.manifest_json
    ):
        return False, "", "", "Paper lacks canonical content or manifest payload"

    live_content_hash = compute_sha256_hex(paper.paper_content_json)
    manifest_text = paper.manifest_content_json or paper.manifest_json
    live_manifest_hash = compute_sha256_hex(manifest_text)

    if live_content_hash != assignment.paper_content_hash_snapshot or (
        paper.paper_content_hash is not None
        and paper.paper_content_hash != assignment.paper_content_hash_snapshot
    ):
        return (
            False,
            live_content_hash,
            live_manifest_hash,
            "Snapshot mismatch: live paper content hash differs from assignment snapshot",
        )
    if live_manifest_hash != assignment.manifest_hash_snapshot or (
        paper.manifest_content_hash is not None
        and paper.manifest_content_hash != assignment.manifest_hash_snapshot
    ):
        return (
            False,
            live_content_hash,
            live_manifest_hash,
            "Snapshot mismatch: live paper manifest hash differs from assignment snapshot",
        )
    return True, live_content_hash, live_manifest_hash, None


def _build_stripped_delivery_payload_bytes(
    assignment: CentreExamAssignment,
    *,
    package_public_id: str,
    package_version: int,
) -> bytearray:
    """Build answer-key-free exam delivery payload in mutable bytearray for in-memory encryption."""
    raw_questions = json.loads(assignment.paper.paper_content_json or "[]")
    stripped_questions = [
        {
            "position": int(q["position"]),
            "question_ref": str(q["question_ref"]),
            "topic_name": str(q["topic_name"]),
            "difficulty": str(q["difficulty"]),
            "text": str(q["text"]),
            "option_a": str(q["option_a"]),
            "option_b": str(q["option_b"]),
            "option_c": str(q["option_c"]),
            "option_d": str(q["option_d"]),
        }
        for q in sorted(raw_questions, key=lambda item: int(item["position"]))
    ]
    payload = {
        "assignment_id": assignment.public_id,
        "batch_id": assignment.batch.public_id,
        "centre_code": assignment.centre.centre_code,
        "centre_id": assignment.centre.public_id,
        "duration_minutes": assignment.exam_session.duration_minutes,
        "exam_date": assignment.exam_session.exam_date.isoformat(),
        "format_version": FORMAT_VERSION,
        "package_id": package_public_id,
        "package_version": int(package_version),
        "paper_id": assignment.paper.public_id,
        "paper_index": assignment.paper.paper_index,
        "questions": stripped_questions,
        "session_id": assignment.exam_session.public_id,
        "session_title": assignment.exam_session.title,
    }
    return bytearray(canonical_json_bytes(payload))


def _load_package_full(db: Session, package_id: int) -> ExamPackage:
    return db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.assignment),
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.exam_session),
            joinedload(ExamPackage.paper),
            joinedload(ExamPackage.batch),
            joinedload(ExamPackage.creator),
            joinedload(ExamPackage.revoker),
            joinedload(ExamPackage.downloads),
            joinedload(ExamPackage.verifications),
        )
        .where(ExamPackage.id == package_id)
    )  # type: ignore[return-value]


def _get_assignment_for_packaging(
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


def generate_package_for_assignment(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
    centre_public_id: str | None = None,
    force_regenerate: bool = False,
    regenerate_reason: str | None = None,
    acquire_lock: bool = True,
) -> tuple[ExamPackage, bool]:
    """Generate (or idempotently return) an encrypted, Ed25519-signed SEP3B package."""
    assignment = _get_assignment_for_packaging(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    assignment_id = assignment.id
    lock = _get_assignment_lock(assignment_id) if acquire_lock else None
    if lock is not None:
        lock.acquire()
    try:
        # On SQLite WAL, acquire write lock via BEGIN IMMEDIATE before taking a read snapshot
        # so concurrent requests wait cleanly on busy_timeout instead of hitting read->write SQLITE_BUSY.
        if (
            db.bind is not None
            and db.bind.dialect.name == "sqlite"
            and not db.new
            and not db.dirty
            and not db.deleted
        ):
            db.rollback()
            db.execute(text("BEGIN IMMEDIATE"))
        return _generate_package_locked(
            db,
            assignment_id=assignment_id,
            actor=actor,
            force_regenerate=force_regenerate,
            regenerate_reason=regenerate_reason,
        )
    finally:
        if lock is not None:
            lock.release()


def _record_generation_failure_audit(
    db: Session,
    *,
    actor: User,
    assignment_public_id: str,
    reason: str,
) -> None:
    record_audit_event(
        db,
        event_type="PACKAGE_GENERATION_FAILED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ASSIGNMENT",
        target_ref=assignment_public_id,
        details={"reason": reason},
        commit=True,
    )


def _generate_package_locked(
    db: Session,
    *,
    assignment_id: int,
    actor: User,
    force_regenerate: bool,
    regenerate_reason: str | None,
) -> tuple[ExamPackage, bool]:
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
            joinedload(CentreExamAssignment.batch),
        )
        .where(CentreExamAssignment.id == assignment_id)
        .execution_options(populate_existing=True)
    )
    assert assignment is not None

    if assignment.status in TERMINAL_ASSIGNMENT_STATUSES:
        reason = f"Cannot generate package for assignment in terminal state '{assignment.status.value}'"
        _record_generation_failure_audit(
            db, actor=actor, assignment_public_id=assignment.public_id, reason=reason
        )
        raise InvalidStateError(reason)

    if not assignment.centre.is_active:
        reason = f"Centre '{assignment.centre.centre_code}' is inactive"
        _record_generation_failure_audit(
            db, actor=actor, assignment_public_id=assignment.public_id, reason=reason
        )
        raise InvalidStateError(reason)

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        reason = "Master X25519 key ceremony is not initialized"
        _record_generation_failure_audit(
            db, actor=actor, assignment_public_id=assignment.public_id, reason=reason
        )
        raise InvalidStateError(reason)

    settings = get_settings()
    signing_settings = get_signing_settings()

    snapshot_ok, live_content_hash, live_manifest_hash, mismatch_detail = (
        _verify_assignment_source_snapshots(assignment)
    )
    current_pkg = db.scalar(
        select(ExamPackage)
        .where(
            ExamPackage.assignment_id == assignment.id,
            ExamPackage.is_current.is_(True),
        )
        .execution_options(populate_existing=True)
    )

    if not snapshot_ok and not force_regenerate:
        _record_generation_failure_audit(
            db,
            actor=actor,
            assignment_public_id=assignment.public_id,
            reason=mismatch_detail or "Snapshot mismatch",
        )
        raise InvalidStateError(mismatch_detail or "Snapshot mismatch")

    if current_pkg is not None:
        if current_pkg.status == PackageStatus.GENERATING:
            raise InvalidStateError("Package generation is already in progress")

        snapshots_unchanged = (
            current_pkg.source_paper_content_hash == assignment.paper_content_hash_snapshot
            and current_pkg.source_manifest_hash == assignment.manifest_hash_snapshot
            and snapshot_ok
        )
        if not force_regenerate:
            if not snapshots_unchanged:
                reason = "Snapshot changed since existing package; explicit authorized regenerate required"
                _record_generation_failure_audit(
                    db,
                    actor=actor,
                    assignment_public_id=assignment.public_id,
                    reason=reason,
                )
                raise InvalidStateError(reason)
            return _load_package_full(db, current_pkg.id), True

        # Explicit authorized regenerate/supersede
        if not regenerate_reason or len(regenerate_reason.strip()) < 3:
            raise FieldValidationError(
                "regenerate_reason",
                "An explicit regenerate_reason (>= 3 chars) is required to supersede an existing package",
            )

    signing_key = _ensure_active_signing_key(
        db,
        key_id=signing_settings.key_id,
        private_key_b64=signing_settings.private_key_b64,
    )

    max_ver = db.scalar(
        select(func.max(ExamPackage.version)).where(
            ExamPackage.assignment_id == assignment.id
        )
    )
    next_version = int(max_ver or 0) + 1
    now = utc_now()
    package_public_id = new_uuid()
    store = get_central_store(settings)
    written_rel_path: str | None = None

    # Supersede prior current package first inside the transaction if force_regenerate
    superseded_old: ExamPackage | None = None
    if current_pkg is not None and force_regenerate:
        superseded_old = current_pkg
        superseded_old.status = PackageStatus.SUPERSEDED
        superseded_old.is_current = False
        superseded_old.updated_at = now
        db.flush()

    pkg = ExamPackage(
        public_id=package_public_id,
        assignment_id=assignment.id,
        centre_id=assignment.centre_id,
        exam_session_id=assignment.exam_session_id,
        paper_id=assignment.paper_id,
        batch_id=assignment.batch_id,
        version=next_version,
        is_current=True,
        status=PackageStatus.GENERATING,
        format_version=FORMAT_VERSION,
        chunk_size=settings.package_chunk_size_bytes,
        source_paper_content_hash=live_content_hash or assignment.paper_content_hash_snapshot,
        source_manifest_hash=live_manifest_hash or assignment.manifest_hash_snapshot,
        created_by=actor.id,
        created_at=now,
        updated_at=now,
    )
    db.add(pkg)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if not force_regenerate:
            winner = db.scalar(
                select(ExamPackage).where(
                    ExamPackage.assignment_id == assignment.id,
                    ExamPackage.is_current.is_(True),
                )
            )
            if winner is not None:
                return _load_package_full(db, winner.id), True
        raise InvalidStateError(
            "Concurrent package generation conflict; please retry"
        ) from exc

    try:
        if superseded_old is not None:
            superseded_old.superseded_by_package_id = pkg.id
            invalidate_readiness_checks(
                db,
                assignment_id=assignment.id,
                package_id=superseded_old.id,
                reason=f"Package v{superseded_old.version} superseded by v{next_version}: {regenerate_reason}",
            )
            from app.services.release_service import abort_releases_for_revocation

            abort_releases_for_revocation(
                db,
                package_id=superseded_old.id,
                actor=actor,
                reason=f"Package v{superseded_old.version} superseded by v{next_version}: {regenerate_reason}",
            )
            record_audit_event(
                db,
                event_type="PACKAGE_SUPERSEDED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="PACKAGE",
                target_ref=superseded_old.public_id,
                details={
                    "old_version": superseded_old.version,
                    "new_package_public_id": pkg.public_id,
                    "new_version": next_version,
                    "reason": regenerate_reason,
                },
            )

        plaintext_buf = _build_stripped_delivery_payload_bytes(
            assignment,
            package_public_id=pkg.public_id,
            package_version=next_version,
        )
        sealed = envelope.seal_phase3b_package_bytes(
            master_public_key_b64=master_cfg.public_key_b64,
            plaintext_buffer=plaintext_buf,
            centre_id=assignment.centre.public_id,
            session_id=assignment.exam_session.public_id,
            assignment_id=assignment.public_id,
            paper_id=assignment.paper.public_id,
            paper_batch_id=assignment.batch.public_id,
            package_id=pkg.public_id,
            package_version=next_version,
            format_version=FORMAT_VERSION,
        )

        wrapped_key_block = {
            "aad_context": sealed.aad_context,
            "algorithm": "X25519-HKDF-SHA256-AES256GCM",
            "ephemeral_pub_b64": sealed.ephemeral_pub_b64,
            "recipient_key_ref": sealed.recipient_key_ref,
            "wrap_nonce_b64": sealed.wrap_nonce_b64,
            "wrapped_dek_b64": sealed.wrapped_dek_b64,
        }
        wrapped_key_block_bytes = canonical_json_bytes(wrapped_key_block)
        wrapped_key_ref = hashlib.sha256(wrapped_key_block_bytes).hexdigest()

        content_sha256 = hashlib.sha256(sealed.ciphertext).hexdigest()
        ciphertext_chunk_hashes = compute_chunk_hashes(
            sealed.ciphertext, settings.package_chunk_size_bytes
        )

        manifest_obj = {
            "assignment_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "centre_id": assignment.centre.public_id,
            "chunk_size": settings.package_chunk_size_bytes,
            "ciphertext_chunk_hashes": ciphertext_chunk_hashes,
            "ciphertext_size_bytes": len(sealed.ciphertext),
            "content_sha256": content_sha256,
            "created_at": format_utc_timestamp(now),
            "duration_minutes": assignment.exam_session.duration_minutes,
            "encryption_algorithm": "AES-256-GCM",
            "end_utc": format_utc_timestamp(assignment.exam_session.end_utc),
            "exam_date": assignment.exam_session.exam_date.isoformat(),
            "format_version": FORMAT_VERSION,
            "key_wrap_algorithm": "X25519-HKDF-SHA256-AES256GCM",
            "package_id": pkg.public_id,
            "package_version": next_version,
            "paper_batch_id": assignment.batch.public_id,
            "paper_id": assignment.paper.public_id,
            "paper_index": assignment.paper.paper_index,
            "recipient_key_ref": sealed.recipient_key_ref,
            "session_id": assignment.exam_session.public_id,
            "signing_algorithm": signing.SIGNING_ALGORITHM,
            "signing_key_id": signing_key.key_id,
            "source_manifest_hash": pkg.source_manifest_hash,
            "source_paper_content_hash": pkg.source_paper_content_hash,
            "start_utc": format_utc_timestamp(assignment.exam_session.start_utc),
            "timezone": assignment.exam_session.timezone,
            "wrapped_key_ref": wrapped_key_ref,
        }
        manifest_bytes = canonical_json_bytes(manifest_obj)
        manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        signature_bytes = signing.sign_manifest_bytes(
            manifest_bytes, private_key_b64=signing_settings.private_key_b64
        )
        signature_b64 = base64.b64encode(signature_bytes).decode("ascii")

        container_bytes = encode_container(
            manifest_bytes=manifest_bytes,
            signature_bytes=signature_bytes,
            wrapped_key_block_bytes=wrapped_key_block_bytes,
            payload_nonce=sealed.payload_nonce,
            ciphertext=sealed.ciphertext,
            max_bytes=settings.package_max_bytes,
        )

        rel_path = (
            f"{assignment.centre.public_id}/{assignment.public_id}"
            f"/v{next_version}/{pkg.public_id}.sep3b"
        )
        stored = store.write_atomic(
            relative_path=rel_path,
            data=container_bytes,
            chunk_size=settings.package_chunk_size_bytes,
        )
        written_rel_path = stored.relative_path

        pkg.central_storage_path = stored.relative_path
        pkg.size_bytes = stored.size_bytes
        pkg.ciphertext_size_bytes = len(sealed.ciphertext)
        pkg.file_sha256 = stored.file_sha256
        pkg.container_chunk_hashes_json = canonical_json_bytes(
            stored.container_chunk_hashes
        ).decode("ascii")
        pkg.ciphertext_chunk_hashes_json = canonical_json_bytes(
            ciphertext_chunk_hashes
        ).decode("ascii")
        pkg.content_sha256 = content_sha256
        pkg.manifest_json = manifest_bytes.decode("utf-8")
        pkg.manifest_sha256 = manifest_sha256
        pkg.manifest_signature_b64 = signature_b64
        pkg.signing_key_id = signing_key.key_id
        pkg.recipient_key_ref = sealed.recipient_key_ref
        pkg.wrapped_key_ref = wrapped_key_ref
        pkg.status = PackageStatus.GENERATED
        pkg.updated_at = utc_now()

        record_audit_event(
            db,
            event_type="PACKAGE_GENERATED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="PACKAGE",
            target_ref=pkg.public_id,
            details={
                "assignment_public_id": assignment.public_id,
                "centre_code": assignment.centre.centre_code,
                "package_version": next_version,
                "format_version": FORMAT_VERSION,
                "manifest_sha256": manifest_sha256,
                "content_sha256": content_sha256,
                "signing_key_id": signing_key.key_id,
                "size_bytes": stored.size_bytes,
            },
        )
        db.commit()
        from app.services import violation_detector_service

        violation_detector_service.detect_violations_for_paper_safe(
            assignment.paper_id, "PACKAGE_CREATION"
        )
        return _load_package_full(db, pkg.id), False
    except Exception:
        db.rollback()
        if written_rel_path is not None:
            try:
                target = store.resolve_safe(written_rel_path)
                if target.exists():
                    target.unlink(missing_ok=True)
            except Exception:
                pass
        raise


def get_package_detail(
    db: Session,
    *,
    package_public_id: str,
    centre_public_id: str | None = None,
) -> ExamPackage:
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.assignment),
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.exam_session),
            joinedload(ExamPackage.paper),
            joinedload(ExamPackage.batch),
            joinedload(ExamPackage.creator),
            joinedload(ExamPackage.revoker),
            joinedload(ExamPackage.downloads),
            joinedload(ExamPackage.verifications),
        )
        .where(ExamPackage.public_id == package_public_id)
    )
    if pkg is None:
        raise NotFoundError("Exam package not found")
    if centre_public_id is not None and pkg.centre.public_id != centre_public_id:
        raise NotFoundError("Exam package does not belong to the specified centre")
    return pkg


def list_packages(
    db: Session,
    *,
    assignment_public_id: str | None = None,
    centre_public_id: str | None = None,
    status: PackageStatus | None = None,
    current_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedPackages:
    stmt = (
        select(ExamPackage)
        .join(ExamPackage.assignment)
        .join(ExamPackage.centre)
    )
    count_stmt = (
        select(func.count(ExamPackage.id))
        .select_from(ExamPackage)
        .join(ExamPackage.assignment)
        .join(ExamPackage.centre)
    )
    filters = []
    if assignment_public_id:
        filters.append(CentreExamAssignment.public_id == assignment_public_id)
    if centre_public_id:
        filters.append(ExamPackage.centre.has(public_id=centre_public_id))
    if status is not None:
        filters.append(ExamPackage.status == status)
    if current_only:
        filters.append(ExamPackage.is_current.is_(True))

    if filters:
        stmt = stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    items = list(
        db.scalars(
            stmt.options(
                joinedload(ExamPackage.assignment),
                joinedload(ExamPackage.centre),
                joinedload(ExamPackage.exam_session),
                joinedload(ExamPackage.paper),
                joinedload(ExamPackage.batch),
                joinedload(ExamPackage.creator),
                joinedload(ExamPackage.revoker),
                joinedload(ExamPackage.downloads),
                joinedload(ExamPackage.verifications),
            )
            .order_by(ExamPackage.created_at.desc(), ExamPackage.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    return PaginatedPackages(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def list_assignment_package_versions(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str | None = None,
) -> list[ExamPackage]:
    assignment = _get_assignment_for_packaging(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    return list(
        db.scalars(
            select(ExamPackage)
            .options(
                joinedload(ExamPackage.assignment),
                joinedload(ExamPackage.centre),
                joinedload(ExamPackage.exam_session),
                joinedload(ExamPackage.paper),
                joinedload(ExamPackage.batch),
                joinedload(ExamPackage.creator),
                joinedload(ExamPackage.revoker),
                joinedload(ExamPackage.downloads),
                joinedload(ExamPackage.verifications),
            )
            .where(ExamPackage.assignment_id == assignment.id)
            .order_by(ExamPackage.version.desc())
        )
        .unique()
        .all()
    )


def revoke_package(
    db: Session,
    *,
    package_public_id: str,
    reason: str,
    actor: User,
    centre_public_id: str | None = None,
) -> ExamPackage:
    pkg = get_package_detail(
        db,
        package_public_id=package_public_id,
        centre_public_id=centre_public_id,
    )
    if pkg.status in {PackageStatus.REVOKED, PackageStatus.SUPERSEDED}:
        raise InvalidStateError(
            f"Cannot revoke package in '{pkg.status.value}' state"
        )
    if not reason or len(reason.strip()) < 3:
        raise FieldValidationError(
            "reason", "Revocation requires a reason of at least 3 characters"
        )

    now = utc_now()
    prev_status = pkg.status.value
    pkg.status = PackageStatus.REVOKED
    pkg.is_current = False
    pkg.revoke_reason = reason.strip()
    pkg.revoked_by = actor.id
    pkg.revoked_at = now
    pkg.updated_at = now

    invalidate_readiness_checks(
        db,
        assignment_id=pkg.assignment_id,
        package_id=pkg.id,
        reason=f"Package v{pkg.version} revoked: {pkg.revoke_reason}",
    )

    from app.services.release_service import abort_releases_for_revocation

    abort_releases_for_revocation(
        db,
        package_id=pkg.id,
        actor=actor,
        reason=f"Package v{pkg.version} revoked: {pkg.revoke_reason}",
    )

    record_audit_event(
        db,
        event_type="PACKAGE_REVOKED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="PACKAGE",
        target_ref=pkg.public_id,
        details={
            "previous_status": prev_status,
            "package_version": pkg.version,
            "centre_code": pkg.centre.centre_code,
            "assignment_public_id": pkg.assignment.public_id,
            "reason": pkg.revoke_reason,
        },
    )
    db.commit()
    return _load_package_full(db, pkg.id)


def list_signing_keys(db: Session) -> list[SigningKey]:
    return list(
        db.scalars(select(SigningKey).order_by(SigningKey.created_at.desc())).all()
    )
