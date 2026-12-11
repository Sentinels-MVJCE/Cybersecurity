"""Admin API routes for non-blocking Setter-Limit Violation reports and step-up resolution."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import SessionContext, get_session_context, require_admin
from app.models import SetterLimitViolation, User
from app.schemas.violation import (
    SetterLimitViolationOut,
    ViolationResolveRequest,
    ViolationScanResultOut,
)
from app.services import violation_detector_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/admin/violations", tags=["violations"])


def _to_out(rec: SetterLimitViolation) -> SetterLimitViolationOut:
    paper = getattr(rec, "paper", None)
    try:
        q_pubs = json.loads(rec.question_public_ids_json or "[]")
    except Exception:
        q_pubs = []
    try:
        details = json.loads(rec.details_json or "{}")
    except Exception:
        details = {}
    return SetterLimitViolationOut(
        public_id=rec.public_id,
        paper_id=rec.paper_id,
        paper_public_id=rec.paper_public_id,
        unique_paper_key=paper.unique_paper_key if paper else None,
        paper_version=rec.paper_version,
        paper_badge=paper.setter_limit_violation_badge if paper else None,
        setter_username=rec.setter_username,
        violation_type=rec.violation_type,
        question_count=rec.question_count,
        limit_value=rec.limit_value,
        question_public_ids=list(q_pubs),
        detection_point=rec.detection_point,
        severity=rec.severity,
        status=rec.status,
        investigation_case_public_id=rec.investigation_case_public_id,
        investigation_case_reference=rec.investigation_case_reference,
        details=details if isinstance(details, dict) else {},
        resolved_by_username=rec.resolved_by_username,
        resolution_reason=rec.resolution_reason,
        resolved_at=rec.resolved_at,
        detected_at=rec.detected_at,
        updated_at=rec.updated_at,
    )


@router.get("", response_model=list[SetterLimitViolationOut])
def list_setter_limit_violations(
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    violation_type: str | None = Query(default=None, max_length=40),
    paper_public_id: str | None = Query(default=None, max_length=64),
    setter_username: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=300),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[SetterLimitViolationOut]:
    try:
        rows = violation_detector_service.list_violations(
            db,
            status_filter=status_filter,
            violation_type=violation_type,
            paper_public_id=paper_public_id,
            setter_username=setter_username,
            limit=limit,
        )
        return [_to_out(r) for r in rows]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/scan", response_model=ViolationScanResultOut)
def trigger_violation_scan(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ViolationScanResultOut:
    try:
        res = violation_detector_service.scan_all_non_completed_papers(
            db, detection_point="SCHEDULED_RESCAN"
        )
        return ViolationScanResultOut(**res)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{violation_public_id}", response_model=SetterLimitViolationOut)
def get_setter_limit_violation_detail(
    violation_public_id: str,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SetterLimitViolationOut:
    try:
        row = violation_detector_service.get_violation_detail(
            db, violation_public_id=violation_public_id
        )
        return _to_out(row)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{violation_public_id}/acknowledge", response_model=SetterLimitViolationOut)
def acknowledge_violation(
    violation_public_id: str,
    payload: ViolationResolveRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> SetterLimitViolationOut:
    try:
        row = violation_detector_service.resolve_violation_status(
            db,
            violation_public_id=violation_public_id,
            target_status="ACKNOWLEDGED",
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return _to_out(row)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{violation_public_id}/false-alarm", response_model=SetterLimitViolationOut)
def mark_violation_false_alarm(
    violation_public_id: str,
    payload: ViolationResolveRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> SetterLimitViolationOut:
    try:
        row = violation_detector_service.resolve_violation_status(
            db,
            violation_public_id=violation_public_id,
            target_status="FALSE_ALARM",
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return _to_out(row)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
