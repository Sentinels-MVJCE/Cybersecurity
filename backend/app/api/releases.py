"""Administrator routes for Phase 3C centre authorization codes & secure in-memory release."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_assignment_release_out,
    to_centre_auth_code_out,
)
from app.core.config import get_settings
from app.core.db import get_db
from app.core.permissions import require_admin, require_key_custodian
from app.models import AssignmentRelease, KeyCustodian, User
from app.schemas.releases import (
    AssignmentReleaseOut,
    AuthCodeProvisionRequest,
    AuthCodeRevokeRequest,
    CentreAuthCodeOut,
    CentreAuthCodeProvisionOut,
    ReleaseActionReasonRequest,
    ReleaseCustodianShareRequest,
    ReleaseTriggerRequest,
    ValidateAuthCodeRequest,
)
from app.services import release_service
from app.services.exceptions import ServiceError
from app.services.release_memory import released_paper_store, share_vault

router = APIRouter(
    prefix="/api/admin/releases",
    tags=["admin-releases"],
    dependencies=[Depends(require_admin)],
)


def _serialize_release(
    db: Session,
    release: AssignmentRelease,
    *,
    current_user: User,
    is_custodian: bool | None = None,
) -> AssignmentReleaseOut:
    settings = get_settings()
    if is_custodian is None:
        cust_row = db.scalar(
            select(KeyCustodian.id).where(
                KeyCustodian.user_id == current_user.id,
                KeyCustodian.is_active.is_(True),
            )
        )
        is_custodian = cust_row is not None
    return to_assignment_release_out(
        release,
        current_user=current_user,
        current_user_is_custodian=is_custodian,
        deployment_mode=settings.app_deployment_mode,
        in_memory_shares_present=share_vault.count_shares(release.public_id),
        in_memory_plaintext_active=(
            released_paper_store.get_handle(release.public_id) is not None
        ),
    )


@router.post(
    "/auth-codes",
    response_model=CentreAuthCodeProvisionOut,
    status_code=status.HTTP_201_CREATED,
)
def provision_auth_code(
    payload: AuthCodeProvisionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CentreAuthCodeProvisionOut:
    try:
        res = release_service.provision_centre_auth_code(
            db,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
            ttl_seconds=payload.ttl_seconds,
            actor=current_admin,
        )
        return CentreAuthCodeProvisionOut(
            auth_code_record=to_centre_auth_code_out(res.record),
            raw_authorization_code=res.raw_authorization_code,
            one_time_notice="Record this centre authorization code securely now; it cannot be retrieved again.",
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/auth-codes", response_model=list[CentreAuthCodeOut])
def list_auth_codes(
    assignment_public_id: str | None = Query(default=None, max_length=64),
    centre_public_id: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
) -> list[CentreAuthCodeOut]:
    codes = release_service.list_auth_codes(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    return [to_centre_auth_code_out(c) for c in codes]


@router.post("/auth-codes/{code_public_id}/revoke", response_model=CentreAuthCodeOut)
def revoke_auth_code(
    code_public_id: str,
    payload: AuthCodeRevokeRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CentreAuthCodeOut:
    try:
        code = release_service.revoke_centre_auth_code(
            db,
            code_public_id=code_public_id,
            reason=payload.reason,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return to_centre_auth_code_out(code)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/validate-code", response_model=AssignmentReleaseOut)
def validate_auth_code(
    payload: ValidateAuthCodeRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    client_ip = request.client.host if request.client else "unknown"
    try:
        rel = release_service.validate_auth_code_for_release(
            db,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
            authorization_code=payload.authorization_code,
            actor=current_admin,
            client_ip=client_ip,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("", response_model=list[AssignmentReleaseOut])
def list_assignment_releases(
    centre_public_id: str | None = Query(default=None, max_length=64),
    assignment_public_id: str | None = Query(default=None, max_length=64),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AssignmentReleaseOut]:
    releases = release_service.list_releases(
        db,
        centre_public_id=centre_public_id,
        assignment_public_id=assignment_public_id,
    )
    cust_row = db.scalar(
        select(KeyCustodian.id).where(
            KeyCustodian.user_id == current_admin.id,
            KeyCustodian.is_active.is_(True),
        )
    )
    is_cust = cust_row is not None
    return [
        _serialize_release(db, r, current_user=current_admin, is_custodian=is_cust)
        for r in releases
    ]


@router.get("/assignments/{assignment_public_id}", response_model=AssignmentReleaseOut)
def get_release_for_assignment(
    assignment_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    try:
        rel = release_service.get_release_by_assignment(
            db,
            assignment_public_id=assignment_public_id,
            centre_public_id=centre_public_id,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{release_public_id}", response_model=AssignmentReleaseOut)
def get_release_status(
    release_public_id: str,
    centre_public_id: str | None = Query(default=None, max_length=64),
    assignment_public_id: str | None = Query(default=None, max_length=64),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    try:
        rel = release_service._get_release_by_public_id(
            db,
            release_public_id=release_public_id,
            assignment_public_id=assignment_public_id,
            centre_public_id=centre_public_id,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{release_public_id}/shares", response_model=AssignmentReleaseOut)
def submit_custodian_share(
    release_public_id: str,
    payload: ReleaseCustodianShareRequest,
    custodian_ctx: tuple[User, KeyCustodian] = Depends(require_key_custodian),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    custodian_user, custodian = custodian_ctx
    try:
        rel = release_service.submit_custodian_share(
            db,
            release_public_id=release_public_id,
            custodian_user=custodian_user,
            custodian=custodian,
            share_token=payload.share,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
        )
        return _serialize_release(
            db, rel, current_user=custodian_user, is_custodian=True
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{release_public_id}/unlock", response_model=AssignmentReleaseOut)
def trigger_unlock_and_decrypt(
    release_public_id: str,
    payload: ReleaseTriggerRequest = Body(default_factory=ReleaseTriggerRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    try:
        rel = release_service.trigger_release_and_decrypt(
            db,
            release_public_id=release_public_id,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{release_public_id}/revoke", response_model=AssignmentReleaseOut)
def revoke_assignment_release(
    release_public_id: str,
    payload: ReleaseActionReasonRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    try:
        rel = release_service.revoke_release(
            db,
            release_public_id=release_public_id,
            reason=payload.reason,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{release_public_id}/rearm", response_model=AssignmentReleaseOut)
def rearm_assignment_release(
    release_public_id: str,
    payload: ReleaseActionReasonRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentReleaseOut:
    try:
        rel = release_service.rearm_release_for_rerelease(
            db,
            release_public_id=release_public_id,
            reason=payload.reason,
            centre_public_id=payload.centre_public_id,
            actor=current_admin,
        )
        return _serialize_release(db, rel, current_user=current_admin)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
