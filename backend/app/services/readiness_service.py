"""Stage 3B-3 online package verification wrapper and offline readiness engine."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings, get_signing_settings
from app.models import (
    AssignmentStatus,
    CentreExamAssignment,
    ExamPackage,
    PackageDownload,
    PackageDownloadStatus,
    PackageReadinessCheck,
    PackageStatus,
    PackageVerification,
    ReadinessStatus,
    SigningKey,
    User,
    VerificationMode,
    VerificationOutcome,
)
from app.models.entities import new_uuid, utc_now
from app.security import signing
from app.security.audit import record_audit_event
from app.services.exceptions import InvalidStateError, NotFoundError
from app.services.package_container import canonical_json_bytes
from app.services.package_service import invalidate_readiness_checks
from app.services.package_verifier import TrustedPackageMetadata, verify_package_file
from app.services.storage_service import get_central_store, get_centre_store


def _trusted_keys_map(db: Session) -> dict[str, str]:
    keys = list(db.scalars(select(SigningKey)).all())
    mapping = {k.key_id: k.public_key_b64 for k in keys}
    try:
        s_cfg = get_signing_settings()
        mapping.setdefault(
            s_cfg.key_id, signing.derive_public_key_b64(s_cfg.private_key_b64)
        )
    except RuntimeError:
        pass
    return mapping


def _build_trusted_metadata(pkg: ExamPackage) -> TrustedPackageMetadata:
    return TrustedPackageMetadata(
        expected_centre_id=pkg.centre.public_id,
        expected_centre_code=pkg.centre.centre_code,
        expected_session_id=pkg.exam_session.public_id,
        expected_assignment_id=pkg.assignment.public_id,
        expected_paper_id=pkg.paper.public_id,
        expected_batch_id=pkg.batch.public_id,
        expected_package_id=pkg.public_id,
        expected_version=pkg.version,
        expected_format_version=pkg.format_version,
        expected_manifest_sha256=pkg.manifest_sha256,
        expected_content_sha256=pkg.content_sha256,
        expected_recipient_key_ref=pkg.recipient_key_ref,
        expected_source_paper_content_hash=pkg.source_paper_content_hash,
        expected_source_manifest_hash=pkg.source_manifest_hash,
    )


def _load_verification(db: Session, verification_id: int) -> PackageVerification:
    return db.scalar(
        select(PackageVerification)
        .options(
            joinedload(PackageVerification.package),
            joinedload(PackageVerification.verifier),
        )
        .where(PackageVerification.id == verification_id)
    )  # type: ignore[return-value]


def _load_readiness(db: Session, readiness_id: int) -> PackageReadinessCheck:
    return db.scalar(
        select(PackageReadinessCheck)
        .options(
            joinedload(PackageReadinessCheck.assignment),
            joinedload(PackageReadinessCheck.package),
            joinedload(PackageReadinessCheck.checker),
        )
        .where(PackageReadinessCheck.id == readiness_id)
    )  # type: ignore[return-value]


def verify_package_online(
    db: Session,
    *,
    package_public_id: str,
    actor: User,
    target: str = "centre",
    centre_public_id: str | None = None,
) -> PackageVerification:
    """Verify a package on the centre store (or central store) using the standalone verifier + online DB status."""
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.assignment),
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.exam_session),
            joinedload(ExamPackage.paper),
            joinedload(ExamPackage.batch),
            joinedload(ExamPackage.downloads),
        )
        .where(ExamPackage.public_id == package_public_id)
    )
    if pkg is None:
        raise NotFoundError("Exam package not found")
    if centre_public_id is not None and pkg.centre.public_id != centre_public_id:
        raise NotFoundError("Exam package does not belong to the specified centre")

    settings = get_settings()
    if target == "centre":
        store = get_centre_store(settings)
        completed_dl = next(
            (d for d in pkg.downloads if d.status == PackageDownloadStatus.COMPLETED),
            None,
        )
        if completed_dl is None or not completed_dl.centre_storage_path:
            raise InvalidStateError(
                "Package has not completed download to the centre store yet"
            )
        rel_path = completed_dl.centre_storage_path
        target_path = store.resolve_safe(rel_path)
    else:
        store = get_central_store(settings)
        if not pkg.central_storage_path:
            raise InvalidStateError("Package lacks a central store file path")
        rel_path = pkg.central_storage_path
        target_path = store.resolve_safe(rel_path)

    result = verify_package_file(
        package_path=target_path,
        trusted_public_keys=_trusted_keys_map(db),
        expected=_build_trusted_metadata(pkg),
        max_bytes=settings.package_max_bytes,
        online_status={
            "status": pkg.status.value,
            "is_current": pkg.is_current,
            "revoke_reason": pkg.revoke_reason,
        },
    )

    now = utc_now()
    outcome = (
        VerificationOutcome.PASS
        if result.overall_status == "PASS"
        else VerificationOutcome.FAIL
    )
    ver_row = PackageVerification(
        public_id=new_uuid(),
        package_id=pkg.id,
        mode=VerificationMode.ONLINE,
        overall_status=outcome,
        checks_json=canonical_json_bytes([asdict(c) for c in result.checks]).decode(
            "utf-8"
        ),
        failure_reason=result.failure_reason,
        target_path=rel_path,
        verified_by=actor.id,
        verified_at=now,
    )
    db.add(ver_row)
    db.flush()

    if outcome == VerificationOutcome.PASS:
        if pkg.status == PackageStatus.GENERATED and pkg.is_current:
            pkg.status = PackageStatus.ACTIVE
            pkg.updated_at = now
        record_audit_event(
            db,
            event_type="PACKAGE_VERIFIED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="PACKAGE",
            target_ref=pkg.public_id,
            details={
                "verification_public_id": ver_row.public_id,
                "target": target,
                "package_version": pkg.version,
                "centre_code": pkg.centre.centre_code,
            },
        )
    else:
        invalidate_readiness_checks(
            db,
            assignment_id=pkg.assignment_id,
            package_id=pkg.id,
            reason=f"Verification failed: {result.failure_reason}",
        )
        record_audit_event(
            db,
            event_type="PACKAGE_VERIFICATION_FAILED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="PACKAGE",
            target_ref=pkg.public_id,
            details={
                "verification_public_id": ver_row.public_id,
                "target": target,
                "package_version": pkg.version,
                "centre_code": pkg.centre.centre_code,
                "reason": result.failure_reason,
            },
        )

    db.commit()
    return _load_verification(db, ver_row.id)


def _check_item(name: str, passed: bool, detail: str, ts: str) -> dict[str, str]:
    return {
        "name": name,
        "status": "PASS" if passed else "FAIL",
        "detail": detail,
        "checked_at": ts,
    }


def evaluate_assignment_readiness(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
    centre_public_id: str | None = None,
) -> PackageReadinessCheck:
    """Compute and persist the 10 mandatory offline readiness checks for an assignment."""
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

    settings = get_settings()
    centre_store = get_centre_store(settings)
    now = utc_now()
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # Prefer current package; if none, inspect latest package to report accurate failure reasons
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.downloads),
            joinedload(ExamPackage.verifications),
        )
        .where(
            ExamPackage.assignment_id == assignment.id,
            ExamPackage.is_current.is_(True),
        )
    )
    if pkg is None:
        pkg = db.scalar(
            select(ExamPackage)
            .options(
                joinedload(ExamPackage.downloads),
                joinedload(ExamPackage.verifications),
            )
            .where(ExamPackage.assignment_id == assignment.id)
            .order_by(ExamPackage.version.desc())
            .limit(1)
        )

    max_version = db.scalar(
        select(func.max(ExamPackage.version)).where(
            ExamPackage.assignment_id == assignment.id
        )
    )

    checks: list[dict[str, str]] = []

    # 1. Package generated
    pkg_generated = pkg is not None and pkg.status in {
        PackageStatus.GENERATED,
        PackageStatus.ACTIVE,
    }
    checks.append(
        _check_item(
            "package_generated",
            pkg_generated,
            (
                f"Package v{pkg.version} generated (status={pkg.status.value})"
                if pkg_generated and pkg is not None
                else (
                    f"Latest package v{pkg.version} is in state '{pkg.status.value}'"
                    if pkg is not None
                    else "No encrypted package has been generated for this assignment"
                )
            ),
            ts,
        )
    )

    # 2. Correct (current) package downloaded to centre store
    completed_dl = (
        next(
            (
                d
                for d in pkg.downloads
                if d.status == PackageDownloadStatus.COMPLETED
                and d.centre_id == assignment.centre_id
                and d.bytes_downloaded == pkg.size_bytes
            ),
            None,
        )
        if pkg is not None
        else None
    )
    dl_ok = completed_dl is not None and bool(pkg and pkg.is_current)
    checks.append(
        _check_item(
            "downloaded_to_centre_store",
            dl_ok,
            (
                f"Completed chunk-verified transfer ({completed_dl.bytes_downloaded} bytes)"
                if dl_ok and completed_dl is not None
                else "Current package has not completed download to the centre store"
            ),
            ts,
        )
    )

    # 3. File present at expected location with intact file SHA-256
    file_present = False
    if completed_dl and completed_dl.centre_storage_path and pkg and pkg.file_sha256:
        if centre_store.exists(completed_dl.centre_storage_path):
            actual_bytes = centre_store.read_all(completed_dl.centre_storage_path)
            actual_sha = hashlib.sha256(actual_bytes).hexdigest()
            file_present = (
                len(actual_bytes) == pkg.size_bytes and actual_sha == pkg.file_sha256
            )
    checks.append(
        _check_item(
            "file_present_at_expected_location",
            file_present,
            (
                f"Centre store file present and matches SHA-256 ({completed_dl.centre_storage_path})"
                if file_present and completed_dl
                else "Encrypted file missing, truncated, or hash-mismatched at expected centre path"
            ),
            ts,
        )
    )

    # 4 & 5 & 9: Inspect latest verification within threshold
    latest_ver = pkg.verifications[0] if (pkg is not None and pkg.verifications) else None
    ver_checks_by_name: dict[str, dict[str, str]] = {}
    ver_fresh = False
    if latest_ver is not None:
        cutoff = now - timedelta(seconds=settings.package_readiness_max_age_seconds)
        ver_fresh = latest_ver.verified_at >= cutoff
        ver_checks_by_name = {
            c["name"]: c for c in json.loads(latest_ver.checks_json)
        }

    # Note: readiness requires verification of the centre-store file specifically
    centre_target_matched = (
        latest_ver is not None
        and completed_dl is not None
        and latest_ver.target_path == completed_dl.centre_storage_path
    )
    integrity_ok = (
        latest_ver is not None
        and latest_ver.overall_status == VerificationOutcome.PASS
        and ver_fresh
        and centre_target_matched
        and ver_checks_by_name.get("completeness_and_format", {}).get("status") == "PASS"
        and ver_checks_by_name.get("content_sha256", {}).get("status") == "PASS"
        and ver_checks_by_name.get("manifest_sha256", {}).get("status") == "PASS"
    )
    checks.append(
        _check_item(
            "integrity_verification_passes",
            integrity_ok,
            (
                f"Centre-store verification passed at {latest_ver.verified_at.isoformat()}"
                if integrity_ok and latest_ver is not None
                else (
                    "Latest verification is stale, failed, or did not verify the centre-store file"
                )
            ),
            ts,
        )
    )

    sig_ok = (
        integrity_ok
        and ver_checks_by_name.get("manifest_signature", {}).get("status") == "PASS"
    )
    checks.append(
        _check_item(
            "manifest_signature_valid",
            sig_ok,
            (
                "Ed25519 manifest signature verified against trusted key"
                if sig_ok
                else "Valid centre-store Ed25519 signature verification not present"
            ),
            ts,
        )
    )

    # 6. Centre and assignment references match
    refs_ok = (
        pkg is not None
        and pkg.centre_id == assignment.centre_id
        and pkg.exam_session_id == assignment.exam_session_id
        and pkg.paper_id == assignment.paper_id
        and pkg.batch_id == assignment.batch_id
        and assignment.centre.is_active
        and assignment.status
        not in {
            AssignmentStatus.CANCELLED,
            AssignmentStatus.REVOKED,
            AssignmentStatus.COMPLETED,
        }
        and ver_checks_by_name.get("centre_identity", {}).get("status") == "PASS"
        and ver_checks_by_name.get("session_identity", {}).get("status") == "PASS"
        and ver_checks_by_name.get("assignment_identity", {}).get("status") == "PASS"
        and ver_checks_by_name.get("paper_and_batch_references", {}).get("status")
        == "PASS"
    )
    checks.append(
        _check_item(
            "centre_and_assignment_match",
            refs_ok,
            (
                f"Active centre {assignment.centre.centre_code} and assignment binding verified"
                if refs_ok
                else "Centre, session, assignment, or paper references do not match or centre/assignment is inactive"
            ),
            ts,
        )
    )

    # 7. Package version is current
    version_current_ok = (
        pkg is not None
        and pkg.is_current
        and max_version is not None
        and pkg.version == int(max_version)
        and ver_checks_by_name.get("package_version", {}).get("status") == "PASS"
    )
    checks.append(
        _check_item(
            "package_version_is_current",
            version_current_ok,
            (
                f"Package v{pkg.version} is latest and current"
                if version_current_ok and pkg is not None
                else "Package is missing, outdated, or not marked current"
            ),
            ts,
        )
    )

    # 8. Not revoked or superseded
    not_revoked_ok = (
        pkg is not None
        and pkg.is_current
        and pkg.status
        not in {
            PackageStatus.REVOKED,
            PackageStatus.SUPERSEDED,
            PackageStatus.FAILED,
        }
    )
    checks.append(
        _check_item(
            "not_revoked_or_superseded",
            not_revoked_ok,
            (
                "Package is neither revoked nor superseded"
                if not_revoked_ok
                else (
                    f"Package is {pkg.status.value}"
                    if pkg is not None
                    else "No active package exists"
                )
            ),
            ts,
        )
    )

    # 9. Encrypted data and wrapped-key block present
    enc_present_ok = (
        file_present
        and integrity_ok
        and ver_checks_by_name.get("encryption_metadata_and_aad", {}).get("status")
        == "PASS"
    )
    checks.append(
        _check_item(
            "encrypted_data_and_wrapped_key_present",
            enc_present_ok,
            (
                "AES-256-GCM ciphertext and X25519 wrapped-key block verified in container"
                if enc_present_ok
                else "Encrypted payload or wrapped-key AAD metadata not verified"
            ),
            ts,
        )
    )

    # 10. Sufficient storage available
    free_bytes = centre_store.free_bytes()
    required_free = max((pkg.size_bytes * 2) if pkg else 0, 10 * 1024 * 1024)
    storage_ok = free_bytes >= required_free
    checks.append(
        _check_item(
            "sufficient_storage_available",
            storage_ok,
            (
                f"{free_bytes // (1024 * 1024)} MiB free (>= {required_free // (1024 * 1024)} MiB required)"
                if storage_ok
                else f"Insufficient centre store disk space: {free_bytes} bytes free (< {required_free})"
            ),
            ts,
        )
    )

    all_passed = all(c["status"] == "PASS" for c in checks)
    readiness_status = (
        ReadinessStatus.READY_FOR_OFFLINE_EXAM
        if all_passed
        else ReadinessStatus.NOT_READY
    )

    # Invalidate earlier readiness checks for this assignment before saving fresh check
    invalidate_readiness_checks(
        db,
        assignment_id=assignment.id,
        reason="Superseded by newer readiness evaluation",
    )

    rc = PackageReadinessCheck(
        public_id=new_uuid(),
        assignment_id=assignment.id,
        package_id=pkg.id if pkg else None,
        verification_id=latest_ver.id if latest_ver else None,
        status=readiness_status,
        is_valid=True,
        checks_json=canonical_json_bytes(checks).decode("utf-8"),
        checked_by=actor.id,
        checked_at=now,
    )
    db.add(rc)
    db.flush()

    record_audit_event(
        db,
        event_type="OFFLINE_READINESS_CHECKED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ASSIGNMENT",
        target_ref=assignment.public_id,
        details={
            "readiness_public_id": rc.public_id,
            "package_public_id": pkg.public_id if pkg else None,
            "status": readiness_status.value,
            "centre_code": assignment.centre.centre_code,
        },
    )
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_paper_safe(
        assignment.paper_id, "RELEASE_READINESS"
    )
    return _load_readiness(db, rc.id)


def get_latest_readiness_for_assignment(
    db: Session,
    *,
    assignment_id: int,
    package_id: int | None = None,
) -> PackageReadinessCheck | None:
    stmt = (
        select(PackageReadinessCheck)
        .options(
            joinedload(PackageReadinessCheck.assignment),
            joinedload(PackageReadinessCheck.package),
            joinedload(PackageReadinessCheck.checker),
        )
        .where(PackageReadinessCheck.assignment_id == assignment_id)
        .order_by(PackageReadinessCheck.id.desc())
        .limit(1)
    )
    if package_id is not None:
        stmt = stmt.where(PackageReadinessCheck.package_id == package_id)
    return db.scalar(stmt)
