"""API routes for Admin TOTP enrollment, step-up tokens, step-up paper edits, caps, history, and alerts."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error, to_question_out
from app.core.db import get_db
from app.core.permissions import (
    SessionContext,
    get_session_context,
    require_admin,
    require_admin_deny_candidate,
    session_context_from_request,
)
from app.models import StepupScopeType, User
from app.schemas.question import QuestionCreate, QuestionOut, QuestionUpdate
from app.schemas.stepup import (
    AdminSecurityAlertCountsOut,
    AdminSecurityAlertOut,
    AlertAcknowledgeBatchOut,
    AlertAcknowledgeRequest,
    AlertSingleAcknowledgeRequest,
    PaperQuestionCapOut,
    PaperQuestionCapUpdateRequest,
    QuestionEditHistoryOut,
    StepupIssueOut,
    StepupIssueRequest,
    TotpEnrollConfirmOut,
    TotpEnrollConfirmRequest,
    TotpEnrollStartOut,
    TotpStatusOut,
)
from app.services import stepup_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin",
    tags=["admin-stepup"],
    dependencies=[Depends(require_admin)],
)

alerts_router = APIRouter(
    prefix="/api/admin",
    tags=["admin-security-alerts"],
)


@router.get("/totp/status", response_model=TotpStatusOut)
def get_admin_totp_status(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> TotpStatusOut:
    try:
        return TotpStatusOut(**stepup_service.get_totp_status(db, admin=current_admin))
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/totp/enroll/start", response_model=TotpEnrollStartOut)
def start_admin_totp_enroll(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> TotpEnrollStartOut:
    try:
        return TotpEnrollStartOut(
            **stepup_service.start_totp_enrollment(db, admin=current_admin)
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/totp/enroll/confirm", response_model=TotpEnrollConfirmOut)
def confirm_admin_totp_enroll(
    payload: TotpEnrollConfirmRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> TotpEnrollConfirmOut:
    try:
        return TotpEnrollConfirmOut(
            **stepup_service.confirm_totp_enrollment(
                db, admin=current_admin, totp_code=payload.totp_code
            )
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/stepup/issue", response_model=StepupIssueOut)
def issue_admin_stepup_token(
    payload: StepupIssueRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    db: Session = Depends(get_db),
) -> StepupIssueOut:
    try:
        raw_token, tok, paper_pub, ttl = stepup_service.issue_edit_token(
            db,
            admin=current_admin,
            ctx=ctx,
            password=payload.password,
            totp_code=payload.totp_code,
            recovery_code=payload.recovery_code,
            paper_ref=payload.paper_ref,
            target_ref=payload.target_ref,
            scope_type=payload.scope_type,
        )
        return StepupIssueOut(
            edit_token=raw_token,
            expires_at=tok.expires_at,
            ttl_seconds=ttl,
            scope_type=tok.scope_type,
            paper_public_id=paper_pub,
            target_ref=tok.target_ref,
            session_id=tok.session_id,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/papers/{paper_ref}/questions",
    response_model=QuestionOut,
    status_code=status.HTTP_201_CREATED,
)
def admin_insert_paper_question(
    paper_ref: str,
    payload: QuestionCreate,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        _paper, question = stepup_service.admin_insert_question_in_paper(
            db,
            paper_ref=paper_ref,
            payload=payload,
            admin=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.put("/papers/{paper_ref}/questions/{question_ref}", response_model=QuestionOut)
def admin_edit_paper_question(
    paper_ref: str,
    question_ref: str,
    payload: QuestionUpdate,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        _paper, question = stepup_service.admin_edit_question_in_paper(
            db,
            paper_ref=paper_ref,
            question_ref=question_ref,
            payload=payload,
            admin=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.delete("/papers/{paper_ref}/questions/{question_ref}")
def admin_delete_paper_question(
    paper_ref: str,
    question_ref: str,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    try:
        paper = stepup_service.admin_delete_question_from_paper(
            db,
            paper_ref=paper_ref,
            question_ref=question_ref,
            admin=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return {"message": "Question removed from paper", "paper_public_id": paper.public_id}
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/settings/paper-question-cap", response_model=PaperQuestionCapOut)
def get_paper_question_cap(db: Session = Depends(get_db)) -> PaperQuestionCapOut:
    cap, updater, updated_at = stepup_service.get_effective_paper_question_cap(db)
    return PaperQuestionCapOut(
        paper_question_cap=cap,
        updated_by_username=updater,
        updated_at=updated_at,
    )


@router.put("/settings/paper-question-cap", response_model=PaperQuestionCapOut)
def update_paper_question_cap(
    payload: PaperQuestionCapUpdateRequest,
    current_admin: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> PaperQuestionCapOut:
    try:
        row = stepup_service.update_paper_question_cap(
            db,
            new_cap=payload.paper_question_cap,
            admin=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return PaperQuestionCapOut(
            paper_question_cap=int(row.value),
            updated_by_username=current_admin.username,
            updated_at=row.updated_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/question-edit-history", response_model=list[QuestionEditHistoryOut])
def get_question_edit_history(
    question_public_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[QuestionEditHistoryOut]:
    rows = stepup_service.list_question_edit_history(
        db, question_public_id=question_public_id, limit=limit
    )
    return [
        QuestionEditHistoryOut(
            public_id=r.public_id,
            question_public_id=r.question.public_id,
            paper_public_id=r.paper.public_id if r.paper else None,
            action=r.action.value,
            author_username=r.author.username,
            acting_session_id=r.acting_session_id,
            source_ip=r.source_ip,
            device_fingerprint=r.device_fingerprint,
            created_via=r.created_via.value,
            created_at=r.created_at,
        )
        for r in rows
    ]


@alerts_router.get("/security-alerts", response_model=list[AdminSecurityAlertOut])
def get_admin_security_alerts(
    limit: int = Query(default=200, ge=1, le=500),
    include_acknowledged: bool = Query(default=False),
    event_type: str | None = Query(default=None, max_length=80),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    _admin: User = Depends(require_admin_deny_candidate),
    db: Session = Depends(get_db),
) -> list[AdminSecurityAlertOut]:
    try:
        items = stepup_service.list_security_alerts(
            db,
            limit=limit,
            include_acknowledged=include_acknowledged,
            event_type=event_type,
            date_from=date_from,
            date_to=date_to,
        )
        return [AdminSecurityAlertOut(**item) for item in items]  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@alerts_router.get("/security-alerts/counts", response_model=AdminSecurityAlertCountsOut)
def get_admin_security_alert_counts(
    _admin: User = Depends(require_admin_deny_candidate),
    db: Session = Depends(get_db),
) -> AdminSecurityAlertCountsOut:
    return AdminSecurityAlertCountsOut(**stepup_service.get_security_alert_counts(db))  # type: ignore[arg-type]


@alerts_router.post("/security-alerts/acknowledge", response_model=AlertAcknowledgeBatchOut)
def acknowledge_admin_security_alerts_batch(
    payload: AlertAcknowledgeRequest,
    request: Request,
    current_admin: User = Depends(require_admin_deny_candidate),
    db: Session = Depends(get_db),
) -> AlertAcknowledgeBatchOut:
    try:
        ctx = session_context_from_request(request)
        res = stepup_service.acknowledge_security_alerts(
            db,
            alert_ids=payload.alert_ids,
            note=payload.note,
            admin=current_admin,
            ctx=ctx,
        )
        return AlertAcknowledgeBatchOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@alerts_router.post(
    "/security-alerts/{alert_id}/acknowledge",
    response_model=AlertAcknowledgeBatchOut,
)
def acknowledge_single_admin_security_alert(
    alert_id: str,
    request: Request,
    payload: AlertSingleAcknowledgeRequest | None = None,
    current_admin: User = Depends(require_admin_deny_candidate),
    db: Session = Depends(get_db),
) -> AlertAcknowledgeBatchOut:
    try:
        ctx = session_context_from_request(request)
        res = stepup_service.acknowledge_security_alerts(
            db,
            alert_ids=[alert_id],
            note=payload.note if payload else None,
            admin=current_admin,
            ctx=ctx,
        )
        return AlertAcknowledgeBatchOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
