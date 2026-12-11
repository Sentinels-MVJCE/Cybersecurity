"""API routes for Leak-Response Lock reporting, manual admin locks, and unlock approvals."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.serializers import handle_service_error
from app.core.auth import TokenError, decode_access_token
from app.core.config import get_settings
from app.core.db import get_db
from app.core.permissions import (
    SessionContext,
    get_current_candidate_session,
    get_session_context,
    require_admin,
    require_admin_deny_candidate,
    session_context_from_request,
)
from app.models import LeakReport, LeakReportStatus, Paper, PaperQuestion, StepupScopeType, User
from app.schemas.leak_response import (
    AdminManualLockRequest,
    BulkFalseAlarmRequest,
    BulkFalseAlarmResultOut,
    DecoySharePayloadOut,
    LeakReportCreateRequest,
    LeakReportOut,
    LeakSetterScopeOut,
    LeakSetterScopeUpdateRequest,
    LeakUnlockResultOut,
    LeakedPaperReportOut,
    UnlockFalseAlarmRequest,
    UnlockWithReplacementRequest,
)
from app.services import leak_response_service, stepup_service
from app.services.exceptions import ServiceError

router = APIRouter(tags=["leak-response"])


def _to_leak_report_out(
    rec: LeakReport,
    *,
    idempotent_replay: bool = False,
    counts: dict[str, int] | None = None,
    include_decoy: bool = False,
) -> LeakReportOut:
    c = counts or {}
    return LeakReportOut(
        public_id=rec.public_id,
        source=rec.source,
        reporter_username=rec.reporter_username,
        question_public_id=rec.question.public_id,
        paper_public_id=rec.paper.public_id if rec.paper else None,
        session_public_id=rec.exam_session.public_id if rec.exam_session else None,
        client_request_id=rec.client_request_id,
        reason=rec.reason,
        investigation_flag=rec.investigation_flag,
        leak_setter_scope=getattr(rec, "leak_setter_scope", None),
        affected_setter_username=getattr(rec, "affected_setter_username", None),
        locked_setter_questions_count=int(getattr(rec, "locked_setter_questions_count", 0) or 0),
        locked_paper_public_ids=(
            json.loads(rec.locked_paper_public_ids_json)
            if getattr(rec, "locked_paper_public_ids_json", None)
            else []
        ),
        status=rec.status,
        replacement_question_public_id=(
            rec.replacement_question.public_id if rec.replacement_question else None
        ),
        resolved_by_username=rec.resolver.username if rec.resolver else None,
        resolution_reason=rec.resolution_reason,
        resolved_at=rec.resolved_at,
        created_at=rec.created_at,
        idempotent_replay=idempotent_replay,
        locked_papers_count=c.get("locked_papers_count", 0),
        revoked_packages_count=c.get("revoked_packages_count", 0),
        invalidated_releases_count=c.get("invalidated_releases_count", 0),
        decoy_share=(
            DecoySharePayloadOut(
                **leak_response_service.build_decoy_share_payload(rec.question.public_id)
            )
            if include_decoy
            else None
        ),
    )


def _resolve_optional_user(request: Request, db: Session) -> User | None:
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if not token:
        return None
    try:
        payload = decode_access_token(token, settings)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc
    user = db.get(User, payload.user_id)
    if user is None or not user.is_active or user.role.value != payload.role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication session",
        )
    return user


@router.get("/api/cbt/share-config")
def get_candidate_share_config() -> dict[str, bool]:
    """Return whether demo candidate share trigger is enabled (default False)."""
    settings = get_settings()
    return {"candidate_share_enabled": settings.candidate_share_enabled}


@router.post("/api/leak-reports", response_model=LeakReportOut, status_code=status.HTTP_201_CREATED)
def submit_leak_report(
    payload: LeakReportCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> LeakReportOut:
    """Report a question leak trigger from an authenticated Setter, Admin, or authorized Candidate."""
    user = _resolve_optional_user(request, db)
    cand = None
    if user is None:
        try:
            cand, _sess = get_current_candidate_session(request, db)
        except HTTPException as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to submit a leak report",
            ) from exc

    try:
        report, replay, counts = leak_response_service.report_leak_and_lock(
            db,
            question_public_id=payload.question_public_id,
            paper_public_id=payload.paper_public_id,
            source=payload.source,
            client_request_id=payload.client_request_id,
            reason=payload.reason,
            reporter_user=user,
            reporter_candidate=cand,
        )
        return _to_leak_report_out(
            report,
            idempotent_replay=replay,
            counts=counts,
            include_decoy=True,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/api/admin/leak-reports", response_model=list[LeakReportOut])
def admin_list_leak_reports(
    status_filter: LeakReportStatus | None = Query(default=None, alias="status"),
    resolved_only: bool = Query(default=False),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[LeakReportOut]:
    rows = leak_response_service.list_leak_reports(
        db, status_filter=status_filter, resolved_only=resolved_only
    )
    return [_to_leak_report_out(r) for r in rows]


@router.get("/api/admin/leak-reports/leaked-papers", response_model=list[LeakedPaperReportOut])
def admin_list_leaked_papers(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[LeakedPaperReportOut]:
    rows = leak_response_service.list_leaked_papers(db)
    return [LeakedPaperReportOut(**r) for r in rows]  # type: ignore[arg-type]


@router.get("/api/admin/settings/leak-setter-scope", response_model=LeakSetterScopeOut)
def get_leak_setter_scope(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakSetterScopeOut:
    scope, updater, updated_at = stepup_service.get_effective_leak_setter_scope(db)
    return LeakSetterScopeOut(
        leak_setter_scope=scope,  # type: ignore[arg-type]
        updated_by_username=updater,
        updated_at=updated_at,  # type: ignore[arg-type]
    )


@router.put("/api/admin/settings/leak-setter-scope", response_model=LeakSetterScopeOut)
def update_leak_setter_scope(
    payload: LeakSetterScopeUpdateRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    db: Session = Depends(get_db),
) -> LeakSetterScopeOut:
    try:
        row = stepup_service.update_leak_setter_scope(
            db,
            new_scope=payload.leak_setter_scope,
            admin=current_admin,
            ctx=ctx,
            reason=payload.reason,
        )
        return LeakSetterScopeOut(
            leak_setter_scope=row.value,  # type: ignore[arg-type]
            updated_by_username=current_admin.username,
            updated_at=row.updated_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/api/admin/papers/{paper_id}/lock", response_model=LeakReportOut)
def admin_manual_lock_paper(
    paper_id: int,
    payload: AdminManualLockRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakReportOut:
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    first_pq = db.scalar(
        select(PaperQuestion)
        .options(joinedload(PaperQuestion.question))
        .where(PaperQuestion.paper_id == paper.id)
        .order_by(PaperQuestion.position.asc())
        .limit(1)
    )
    if first_pq is None:
        raise HTTPException(status_code=409, detail="Paper has no questions to lock")
    try:
        report, replay, counts = leak_response_service.report_leak_and_lock(
            db,
            question_public_id=first_pq.question.public_id,
            paper_public_id=paper.public_id,
            source=leak_response_service.LeakReportSource.ADMIN_MANUAL,
            client_request_id=payload.client_request_id,
            reason=payload.reason,
            reporter_user=current_admin,
        )
        return _to_leak_report_out(report, idempotent_replay=replay, counts=counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/api/admin/batch-papers/{paper_public_id}/lock", response_model=LeakReportOut)
def admin_manual_lock_batch_paper(
    paper_public_id: str,
    payload: AdminManualLockRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakReportOut:
    paper = db.scalar(select(Paper).where(Paper.public_id == paper_public_id))
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    first_pq = db.scalar(
        select(PaperQuestion)
        .options(joinedload(PaperQuestion.question))
        .where(PaperQuestion.paper_id == paper.id)
        .order_by(PaperQuestion.position.asc())
        .limit(1)
    )
    if first_pq is None:
        raise HTTPException(status_code=409, detail="Paper has no questions to lock")
    try:
        report, replay, counts = leak_response_service.report_leak_and_lock(
            db,
            question_public_id=first_pq.question.public_id,
            paper_public_id=paper.public_id,
            source=leak_response_service.LeakReportSource.ADMIN_MANUAL,
            client_request_id=payload.client_request_id,
            reason=payload.reason,
            reporter_user=current_admin,
        )
        return _to_leak_report_out(report, idempotent_replay=replay, counts=counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


def _verify_unlock_stepup(
    db: Session,
    *,
    report_public_id: str,
    admin: User,
    ctx: SessionContext,
    raw_token: str | None,
) -> None:
    report = db.scalar(
        select(LeakReport)
        .options(joinedload(LeakReport.question), joinedload(LeakReport.paper))
        .where(LeakReport.public_id == report_public_id)
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Leak report not found")
    target_paper = report.paper
    if target_paper is None:
        papers = leak_response_service._resolve_target_papers(
            db, question=report.question, paper_public_id=None
        )
        target_paper = papers[0] if papers else None
    stepup_service.require_valid_edit_token(
        db,
        admin=admin,
        ctx=ctx,
        raw_token=raw_token,
        expected_scope=StepupScopeType.PAPER,
        paper_id=target_paper.id if target_paper else None,
    )


@router.post(
    "/api/admin/leak-reports/{report_public_id}/unlock-with-replacement",
    response_model=LeakUnlockResultOut,
)
def admin_unlock_with_replacement(
    report_public_id: str,
    payload: UnlockWithReplacementRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> LeakUnlockResultOut:
    try:
        _verify_unlock_stepup(
            db,
            report_public_id=report_public_id,
            admin=current_admin,
            ctx=ctx,
            raw_token=x_admin_edit_token,
        )
        res = leak_response_service.unlock_with_replacement(
            db,
            report_public_id=report_public_id,
            replacement_question_public_id=payload.replacement_question_public_id,
            reason=payload.reason,
            actor=current_admin,
        )
        return LeakUnlockResultOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/api/admin/leak-reports/{report_public_id}/unlock-false-alarm",
    response_model=LeakUnlockResultOut,
)
def admin_unlock_false_alarm(
    report_public_id: str,
    payload: UnlockFalseAlarmRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> LeakUnlockResultOut:
    try:
        _verify_unlock_stepup(
            db,
            report_public_id=report_public_id,
            admin=current_admin,
            ctx=ctx,
            raw_token=x_admin_edit_token,
        )
        res = leak_response_service.unlock_false_alarm(
            db,
            report_public_id=report_public_id,
            reason=payload.reason,
            actor=current_admin,
        )
        return LeakUnlockResultOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/api/admin/leak-reports/bulk-false-alarm",
    response_model=BulkFalseAlarmResultOut,
)
def admin_bulk_unlock_false_alarm(
    payload: BulkFalseAlarmRequest,
    request: Request,
    current_admin: User = Depends(require_admin_deny_candidate),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> BulkFalseAlarmResultOut:
    try:
        ctx = session_context_from_request(request)
        tok = stepup_service.require_bulk_or_paper_edit_token(
            db,
            admin=current_admin,
            ctx=ctx,
            raw_token=x_admin_edit_token,
        )
        res = leak_response_service.unlock_bulk_false_alarm(
            db,
            report_public_ids=payload.report_public_ids,
            reason=payload.reason,
            actor=current_admin,
            token_scope_type=tok.scope_type,
            token_paper_id=tok.paper_id,
        )
        return BulkFalseAlarmResultOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
