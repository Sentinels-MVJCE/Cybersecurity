"""Administrator routes for Phase 3B encrypted exam packages and resumable downloads."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_package_detail_out,
    to_package_download_out,
    to_package_readiness_out,
    to_package_summary_out,
    to_package_verification_out,
    to_signing_key_out,
)
from app.core.db import get_db
from app.core.permissions import require_admin
from app.models import PackageStatus, User
from app.schemas.packages import (
    ExamPackageDetailOut,
    PackageDownloadOut,
    PackageDownloadResumeRequest,
    PackageDownloadStartRequest,
    PackageGenerateRequest,
    PackageReadinessOut,
    PackageReadinessRequest,
    PackageRevokeRequest,
    PackageVerificationOut,
    PackageVerifyRequest,
    PaginatedExamPackagesOut,
    SigningKeyOut,
)
from app.services import download_service, package_service, readiness_service
from app.services.download_service import (
    PreconditionFailedError,
    RangeNotSatisfiableError,
)
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin/packages",
    tags=["admin-packages"],
    dependencies=[Depends(require_admin)],
)


@router.get("/signing-keys", response_model=list[SigningKeyOut])
def list_signing_keys(db: Session = Depends(get_db)) -> list[SigningKeyOut]:
    keys = package_service.list_signing_keys(db)
    return [to_signing_key_out(k) for k in keys]


@router.post("/generate", response_model=ExamPackageDetailOut)
def generate_package(
    payload: PackageGenerateRequest,
    response: Response,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamPackageDetailOut:
    try:
        pkg, reused = package_service.generate_package_for_assignment(
            db,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
            force_regenerate=payload.force_regenerate,
            regenerate_reason=payload.regenerate_reason,
            actor=current_admin,
        )
        response.status_code = (
            status.HTTP_200_OK if reused else status.HTTP_201_CREATED
        )
        return to_package_detail_out(pkg, reused_existing=reused)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("", response_model=PaginatedExamPackagesOut)
def list_packages(
    assignment_public_id: str | None = Query(default=None, max_length=64),
    centre_public_id: str | None = Query(default=None, max_length=64),
    status_filter: PackageStatus | None = Query(default=None, alias="status"),
    current_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedExamPackagesOut:
    res = package_service.list_packages(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
        status=status_filter,
        current_only=current_only,
        page=page,
        page_size=page_size,
    )
    return PaginatedExamPackagesOut(
        items=[
            to_package_summary_out(
                p,
                latest_readiness=readiness_service.get_latest_readiness_for_assignment(
                    db, assignment_id=p.assignment_id, package_id=p.id
                ),
            )
            for p in res.items
        ],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.get(
    "/assignments/{assignment_public_id}/versions",
    response_model=list[ExamPackageDetailOut],
)
def get_assignment_package_versions(
    assignment_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
) -> list[ExamPackageDetailOut]:
    try:
        versions = package_service.list_assignment_package_versions(
            db,
            assignment_public_id=assignment_public_id,
            centre_public_id=centre_public_id,
        )
        return [to_package_detail_out(v) for v in versions]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{package_public_id}", response_model=ExamPackageDetailOut)
def get_package_detail(
    package_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
) -> ExamPackageDetailOut:
    try:
        pkg = package_service.get_package_detail(
            db,
            package_public_id=package_public_id,
            centre_public_id=centre_public_id,
        )
        rc = readiness_service.get_latest_readiness_for_assignment(
            db, assignment_id=pkg.assignment_id, package_id=pkg.id
        )
        return to_package_detail_out(pkg, latest_readiness=rc)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{package_public_id}/revoke", response_model=ExamPackageDetailOut)
def revoke_package(
    package_public_id: str,
    payload: PackageRevokeRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamPackageDetailOut:
    try:
        pkg = package_service.revoke_package(
            db,
            package_public_id=package_public_id,
            reason=payload.reason,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        rc = readiness_service.get_latest_readiness_for_assignment(
            db, assignment_id=pkg.assignment_id, package_id=pkg.id
        )
        return to_package_detail_out(pkg, latest_readiness=rc)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{package_public_id}/download/start", response_model=PackageDownloadOut)
def start_package_download(
    package_public_id: str,
    payload: PackageDownloadStartRequest = Body(default_factory=PackageDownloadStartRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PackageDownloadOut:
    try:
        dl = download_service.start_or_resume_download(
            db,
            package_public_id=package_public_id,
            centre_public_id=payload.centre_public_id,
            max_chunks=payload.max_chunks,
            resume_only=False,
            actor=current_admin,
        )
        return to_package_download_out(dl)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{package_public_id}/download/resume", response_model=PackageDownloadOut)
def resume_package_download(
    package_public_id: str,
    payload: PackageDownloadResumeRequest = Body(default_factory=PackageDownloadResumeRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PackageDownloadOut:
    try:
        dl = download_service.start_or_resume_download(
            db,
            package_public_id=package_public_id,
            centre_public_id=payload.centre_public_id,
            max_chunks=payload.max_chunks,
            resume_only=True,
            actor=current_admin,
        )
        return to_package_download_out(dl)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{package_public_id}/download", response_model=PackageDownloadOut)
def get_package_download(
    package_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
) -> PackageDownloadOut:
    try:
        dl = download_service.get_package_download_status(
            db,
            package_public_id=package_public_id,
            centre_public_id=centre_public_id,
        )
        return to_package_download_out(dl)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{package_public_id}/stream")
def stream_package_bytes(
    package_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    range_header: str | None = Header(default=None, alias="Range"),
    if_range_header: str | None = Header(default=None, alias="If-Range"),
    db: Session = Depends(get_db),
) -> Response:
    try:
        data, start, end_incl, total_size, etag, is_partial = (
            download_service.read_package_range_for_http(
                db,
                package_public_id=package_public_id,
                range_header=range_header,
                if_range_header=if_range_header,
                centre_public_id=centre_public_id,
            )
        )
        headers = {
            "Accept-Ranges": "bytes",
            "ETag": f'"{etag}"',
            "Content-Length": str(len(data)),
        }
        if is_partial:
            headers["Content-Range"] = f"bytes {start}-{end_incl}/{total_size}"
            return Response(
                content=data,
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type="application/octet-stream",
                headers=headers,
            )
        return Response(
            content=data,
            status_code=status.HTTP_200_OK,
            media_type="application/octet-stream",
            headers=headers,
        )
    except PreconditionFailedError as exc:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED, detail=str(exc)
        ) from exc
    except RangeNotSatisfiableError as exc:
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE, detail=str(exc)
        ) from exc
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{package_public_id}/verify", response_model=PackageVerificationOut)
def verify_package(
    package_public_id: str,
    payload: PackageVerifyRequest = Body(default_factory=PackageVerifyRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PackageVerificationOut:
    try:
        ver = readiness_service.verify_package_online(
            db,
            package_public_id=package_public_id,
            target=payload.target,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return to_package_verification_out(ver)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/assignments/{assignment_public_id}/readiness",
    response_model=PackageReadinessOut,
)
def check_assignment_offline_readiness(
    assignment_public_id: str,
    payload: PackageReadinessRequest = Body(default_factory=PackageReadinessRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PackageReadinessOut:
    try:
        rc = readiness_service.evaluate_assignment_readiness(
            db,
            assignment_public_id=assignment_public_id,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return to_package_readiness_out(rc)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
