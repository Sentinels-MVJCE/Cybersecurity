"""Stage 3B-2 resumable, chunk-verified, atomic centre-store download management."""

from __future__ import annotations

import hashlib
import json
import math
import os

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models import (
    ExamPackage,
    PackageDownload,
    PackageDownloadStatus,
    PackageStatus,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security.audit import record_audit_event
from app.services.exceptions import InvalidStateError, NotFoundError
from app.services.storage_service import StorageError, get_central_store, get_centre_store

ACTIVE_DOWNLOAD_STATUSES = (
    PackageDownloadStatus.PENDING,
    PackageDownloadStatus.IN_PROGRESS,
    PackageDownloadStatus.INCOMPLETE,
)


def _load_download(db: Session, download_id: int) -> PackageDownload:
    return db.scalar(
        select(PackageDownload)
        .options(
            joinedload(PackageDownload.package),
            joinedload(PackageDownload.centre),
            joinedload(PackageDownload.starter),
        )
        .where(PackageDownload.id == download_id)
    )  # type: ignore[return-value]


def _get_downloadable_package(
    db: Session,
    *,
    package_public_id: str,
    centre_public_id: str | None = None,
) -> ExamPackage:
    pkg = db.scalar(
        select(ExamPackage)
        .options(
            joinedload(ExamPackage.centre),
            joinedload(ExamPackage.assignment),
        )
        .where(ExamPackage.public_id == package_public_id)
    )
    if pkg is None:
        raise NotFoundError("Exam package not found")
    if centre_public_id is not None and pkg.centre.public_id != centre_public_id:
        raise NotFoundError("Exam package does not belong to the specified centre")
    if not pkg.is_current or pkg.status in {
        PackageStatus.REVOKED,
        PackageStatus.SUPERSEDED,
        PackageStatus.FAILED,
        PackageStatus.GENERATING,
    }:
        raise InvalidStateError(
            f"Package v{pkg.version} in state '{pkg.status.value}' cannot be downloaded"
        )
    if not pkg.centre.is_active:
        raise InvalidStateError(
            f"Centre '{pkg.centre.centre_code}' is inactive and cannot receive downloads"
        )
    if not pkg.central_storage_path or not pkg.file_sha256 or not pkg.container_chunk_hashes_json:
        raise InvalidStateError("Package lacks central storage metadata")
    return pkg


def _verify_existing_part_prefix(
    part_path, chunk_hashes: list[str], chunk_size: int
) -> tuple[int, int]:
    """Validate existing chunks in .part and return (valid_bytes, valid_chunks)."""
    if not part_path.is_file():
        return 0, 0
    existing_size = part_path.stat().st_size
    valid_bytes = 0
    valid_chunks = 0
    with part_path.open("rb") as fh:
        for idx, expected_hash in enumerate(chunk_hashes):
            if valid_bytes + chunk_size <= existing_size or (
                idx == len(chunk_hashes) - 1 and existing_size > valid_bytes
            ):
                data = fh.read(chunk_size)
                if not data:
                    break
                actual = hashlib.sha256(data).hexdigest()
                if actual != expected_hash:
                    break
                valid_bytes += len(data)
                valid_chunks += 1
            else:
                break
    if valid_bytes != existing_size:
        with part_path.open("r+b") as fh:
            fh.truncate(valid_bytes)
    return valid_bytes, valid_chunks


def _fail_download(
    db: Session,
    *,
    dl: PackageDownload,
    pkg: ExamPackage,
    actor: User,
    reason: str,
) -> PackageDownload:
    dl.status = PackageDownloadStatus.FAILED
    dl.error_detail = reason
    dl.updated_at = utc_now()
    record_audit_event(
        db,
        event_type="PACKAGE_DOWNLOAD_FAILED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="PACKAGE",
        target_ref=pkg.public_id,
        details={
            "download_public_id": dl.public_id,
            "centre_code": pkg.centre.centre_code,
            "bytes_downloaded": dl.bytes_downloaded,
            "reason": reason,
        },
    )
    db.commit()
    return _load_download(db, dl.id)


def start_or_resume_download(
    db: Session,
    *,
    package_public_id: str,
    actor: User,
    centre_public_id: str | None = None,
    max_chunks: int | None = None,
    resume_only: bool = False,
) -> PackageDownload:
    """Copy encrypted package from central store to centre store with chunk verification & atomic promotion."""
    pkg = _get_downloadable_package(
        db,
        package_public_id=package_public_id,
        centre_public_id=centre_public_id,
    )
    settings = get_settings()
    central_store = get_central_store(settings)
    centre_store = get_centre_store(settings)

    chunk_hashes: list[str] = json.loads(pkg.container_chunk_hashes_json or "[]")
    total_chunks = len(chunk_hashes)
    if total_chunks == 0 or pkg.size_bytes <= 0:
        raise InvalidStateError("Package has no verifiable chunks")

    rel_final = (
        f"{pkg.centre.public_id}/{pkg.assignment.public_id}"
        f"/v{pkg.version}/{pkg.public_id}.sep3b"
    )
    rel_part = (
        f"{pkg.centre.public_id}/{pkg.assignment.public_id}"
        f"/v{pkg.version}/.tmp-{pkg.public_id}.sep3b.part"
    )

    active_dl = db.scalar(
        select(PackageDownload).where(
            PackageDownload.package_id == pkg.id,
            PackageDownload.centre_id == pkg.centre_id,
            PackageDownload.status.in_(ACTIVE_DOWNLOAD_STATUSES),
        )
    )

    if active_dl is None:
        if resume_only:
            # Allow resuming a FAILED download cleanly by reviving or creating attempt
            failed_dl = db.scalar(
                select(PackageDownload)
                .where(
                    PackageDownload.package_id == pkg.id,
                    PackageDownload.centre_id == pkg.centre_id,
                    PackageDownload.status == PackageDownloadStatus.FAILED,
                )
                .order_by(PackageDownload.id.desc())
            )
            if failed_dl is None:
                completed_dl = db.scalar(
                    select(PackageDownload)
                    .where(
                        PackageDownload.package_id == pkg.id,
                        PackageDownload.centre_id == pkg.centre_id,
                        PackageDownload.status == PackageDownloadStatus.COMPLETED,
                    )
                    .order_by(PackageDownload.id.desc())
                )
                if completed_dl is not None:
                    return _load_download(db, completed_dl.id)
                raise NotFoundError("No resumable download found for this package")
            active_dl = failed_dl
            active_dl.status = PackageDownloadStatus.IN_PROGRESS
            active_dl.error_detail = None
        else:
            completed_dl = db.scalar(
                select(PackageDownload)
                .where(
                    PackageDownload.package_id == pkg.id,
                    PackageDownload.centre_id == pkg.centre_id,
                    PackageDownload.status == PackageDownloadStatus.COMPLETED,
                )
                .order_by(PackageDownload.id.desc())
            )
            if (
                completed_dl is not None
                and completed_dl.centre_storage_path
                and centre_store.exists(completed_dl.centre_storage_path)
            ):
                return _load_download(db, completed_dl.id)

            now = utc_now()
            active_dl = PackageDownload(
                public_id=new_uuid(),
                package_id=pkg.id,
                centre_id=pkg.centre_id,
                status=PackageDownloadStatus.IN_PROGRESS,
                etag=pkg.file_sha256,
                total_bytes=pkg.size_bytes,
                bytes_downloaded=0,
                chunk_size=pkg.chunk_size,
                total_chunks=total_chunks,
                verified_chunks=0,
                centre_storage_path=None,
                temp_storage_path=rel_part,
                started_by=actor.id,
                started_at=now,
                updated_at=now,
            )
            db.add(active_dl)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                existing = db.scalar(
                    select(PackageDownload).where(
                        PackageDownload.package_id == pkg.id,
                        PackageDownload.centre_id == pkg.centre_id,
                        PackageDownload.status.in_(ACTIVE_DOWNLOAD_STATUSES),
                    )
                )
                if existing is None:
                    raise
                active_dl = existing

            record_audit_event(
                db,
                event_type="PACKAGE_DOWNLOAD_STARTED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="PACKAGE",
                target_ref=pkg.public_id,
                details={
                    "download_public_id": active_dl.public_id,
                    "centre_code": pkg.centre.centre_code,
                    "etag": active_dl.etag,
                    "total_bytes": active_dl.total_bytes,
                },
            )
            db.commit()

    # Validate ETag / central store availability
    if active_dl.etag != pkg.file_sha256:
        return _fail_download(
            db,
            dl=active_dl,
            pkg=pkg,
            actor=actor,
            reason="ETag mismatch against current package version",
        )

    if not central_store.exists(pkg.central_storage_path):
        return _fail_download(
            db,
            dl=active_dl,
            pkg=pkg,
            actor=actor,
            reason="Central encrypted package file is missing",
        )

    part_abs = centre_store.resolve_safe(rel_part)
    part_abs.parent.mkdir(parents=True, exist_ok=True)

    # Verify any existing prefix in .part before resuming
    valid_bytes, valid_chunks = _verify_existing_part_prefix(
        part_abs, chunk_hashes, pkg.chunk_size
    )
    active_dl.bytes_downloaded = valid_bytes
    active_dl.verified_chunks = valid_chunks
    active_dl.status = PackageDownloadStatus.IN_PROGRESS
    active_dl.error_detail = None
    active_dl.updated_at = utc_now()
    db.commit()

    chunks_this_run = 0
    try:
        with part_abs.open("ab") as fh:
            for chunk_idx in range(valid_chunks, total_chunks):
                if max_chunks is not None and chunks_this_run >= max_chunks:
                    break
                start = chunk_idx * pkg.chunk_size
                end_incl = min(pkg.size_bytes - 1, start + pkg.chunk_size - 1)
                chunk_bytes = central_store.read_range(
                    pkg.central_storage_path, start=start, end_inclusive=end_incl
                )
                actual_hash = hashlib.sha256(chunk_bytes).hexdigest()
                if actual_hash != chunk_hashes[chunk_idx]:
                    return _fail_download(
                        db,
                        dl=active_dl,
                        pkg=pkg,
                        actor=actor,
                        reason=f"Chunk {chunk_idx} SHA-256 verification failed during transfer",
                    )
                fh.write(chunk_bytes)
                fh.flush()
                os.fsync(fh.fileno())
                chunks_this_run += 1
                active_dl.bytes_downloaded += len(chunk_bytes)
                active_dl.verified_chunks = chunk_idx + 1
                active_dl.updated_at = utc_now()
    except StorageError as exc:
        return _fail_download(
            db,
            dl=active_dl,
            pkg=pkg,
            actor=actor,
            reason=f"Storage error during chunk transfer: {exc}",
        )

    if active_dl.bytes_downloaded < pkg.size_bytes:
        active_dl.status = PackageDownloadStatus.INCOMPLETE
        active_dl.updated_at = utc_now()
        db.commit()
        return _load_download(db, active_dl.id)

    # Final full-file SHA-256 verification prior to atomic rename
    full_hash = hashlib.sha256(part_abs.read_bytes()).hexdigest()
    if full_hash != pkg.file_sha256:
        return _fail_download(
            db,
            dl=active_dl,
            pkg=pkg,
            actor=actor,
            reason="Full container SHA-256 mismatch prior to promotion",
        )

    final_abs = centre_store.resolve_safe(rel_final)
    final_abs.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part_abs, final_abs)

    now = utc_now()
    active_dl.status = PackageDownloadStatus.COMPLETED
    active_dl.centre_storage_path = rel_final
    active_dl.temp_storage_path = None
    active_dl.completed_at = now
    active_dl.updated_at = now
    record_audit_event(
        db,
        event_type="PACKAGE_DOWNLOAD_COMPLETED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="PACKAGE",
        target_ref=pkg.public_id,
        details={
            "download_public_id": active_dl.public_id,
            "centre_code": pkg.centre.centre_code,
            "etag": active_dl.etag,
            "total_bytes": active_dl.total_bytes,
            "verified_chunks": active_dl.verified_chunks,
        },
    )
    db.commit()
    return _load_download(db, active_dl.id)


def get_package_download_status(
    db: Session,
    *,
    package_public_id: str,
    centre_public_id: str | None = None,
) -> PackageDownload:
    pkg = db.scalar(
        select(ExamPackage)
        .options(joinedload(ExamPackage.centre))
        .where(ExamPackage.public_id == package_public_id)
    )
    if pkg is None:
        raise NotFoundError("Exam package not found")
    if centre_public_id is not None and pkg.centre.public_id != centre_public_id:
        raise NotFoundError("Exam package does not belong to the specified centre")
    dl = db.scalar(
        select(PackageDownload)
        .options(
            joinedload(PackageDownload.package),
            joinedload(PackageDownload.centre),
            joinedload(PackageDownload.starter),
        )
        .where(PackageDownload.package_id == pkg.id)
        .order_by(PackageDownload.id.desc())
        .limit(1)
    )
    if dl is None:
        raise NotFoundError("No download record found for this package")
    return dl


def read_package_range_for_http(
    db: Session,
    *,
    package_public_id: str,
    range_header: str | None,
    if_range_header: str | None,
    centre_public_id: str | None = None,
) -> tuple[bytes, int, int, int, str, bool]:
    """Serve byte ranges with ETag and If-Range semantics for HTTP Range downloads.

    Returns (data, start, end_incl, total_size, etag, is_partial).
    Raises InvalidStateError / ValueError for HTTP 409 / 412 / 416 mapping.
    """
    pkg = _get_downloadable_package(
        db,
        package_public_id=package_public_id,
        centre_public_id=centre_public_id,
    )
    settings = get_settings()
    central_store = get_central_store(settings)
    if not central_store.exists(pkg.central_storage_path or ""):
        raise NotFoundError("Package file missing in central store")

    total_size = pkg.size_bytes
    etag = pkg.file_sha256 or ""

    if if_range_header is not None:
        cleaned_if = if_range_header.strip().strip('"')
        if cleaned_if != etag:
            raise PreconditionFailedError("If-Range ETag does not match current package")

    if not range_header:
        data = central_store.read_all(pkg.central_storage_path)  # type: ignore[arg-type]
        return data, 0, total_size - 1, total_size, etag, False

    raw = range_header.strip().lower()
    if not raw.startswith("bytes="):
        raise RangeNotSatisfiableError("Unsupported Range unit")
    spec = raw[len("bytes=") :]
    if "," in spec or "-" not in spec:
        raise RangeNotSatisfiableError("Invalid Range syntax")
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            suffix = int(end_s)
            if suffix <= 0:
                raise ValueError
            start = max(0, total_size - suffix)
            end_incl = total_size - 1
        else:
            start = int(start_s)
            end_incl = int(end_s) if end_s else total_size - 1
    except ValueError as exc:
        raise RangeNotSatisfiableError("Invalid Range offsets") from exc

    if start < 0 or end_incl < start or start >= total_size:
        raise RangeNotSatisfiableError("Requested byte range out of bounds")
    end_incl = min(end_incl, total_size - 1)
    data = central_store.read_range(
        pkg.central_storage_path, start=start, end_inclusive=end_incl  # type: ignore[arg-type]
    )
    return data, start, end_incl, total_size, etag, True


class PreconditionFailedError(Exception):
    """HTTP 412 If-Range mismatch."""


class RangeNotSatisfiableError(Exception):
    """HTTP 416 Range Not Satisfiable."""
