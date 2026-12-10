"""Candidate-facing Offline CBT routes (strictly isolated from admin/key/answer-key data)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.serializers import handle_service_error
from app.core.config import get_settings
from app.core.db import get_db
from app.core.permissions import get_current_candidate_session
from app.models import CandidateSession, CentreExamAssignment, ExamCandidate
from app.models.entities import utc_now
from app.schemas.cbt import (
    CandidateExamStateOut,
    CandidateLoginRequest,
    CandidateQuestionOut,
    CandidateSaveAnswerOut,
    CandidateSaveAnswerRequest,
    CandidateSubmitOut,
    CandidateSubmitRequest,
    ShuffledOptionOut,
)
from app.security.audit import record_audit_event
from app.services import cbt_service, device_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/cbt", tags=["candidate-cbt"])


@router.post("/login", response_model=CandidateExamStateOut)
def candidate_login(
    payload: CandidateLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> CandidateExamStateOut:
    settings = get_settings()
    if settings.lan_strict_origin_check:
        origin = request.headers.get("origin")
        if origin and origin not in settings.cors_origins:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin login blocked by LAN origin policy",
            )
    client_ip = request.client.host if request.client else "unknown"
    raw_device_token = (
        request.headers.get("x-device-token")
        or request.cookies.get(settings.device_cookie_name)
    )
    bound_device = None
    if settings.require_device_enrolment or raw_device_token:
        target_assignment = db.scalar(
            select(CentreExamAssignment)
            .options(joinedload(CentreExamAssignment.centre))
            .where(CentreExamAssignment.public_id == payload.assignment_public_id)
        )
        if (
            target_assignment is None
            or target_assignment.centre.centre_code != payload.centre_code.strip().upper()
        ):
            record_audit_event(
                db,
                event_type="DEVICE_AUTH_FAILED",
                actor_user_id=None,
                actor_username=payload.roll_number.strip().upper(),
                target_type="ASSIGNMENT",
                target_ref=payload.assignment_public_id,
                details={"reason": "CENTRE_OR_ASSIGNMENT_UNKNOWN", "client_ip": client_ip},
                commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workstation device authentication failed",
            )
        bound_device = device_service.verify_centre_device_token(
            db,
            centre_id=target_assignment.centre_id,
            raw_token=raw_device_token,
        )
        if bound_device is None:
            record_audit_event(
                db,
                event_type="DEVICE_AUTH_FAILED",
                actor_user_id=None,
                actor_username=payload.roll_number.strip().upper(),
                target_type="CENTRE",
                target_ref=target_assignment.centre.public_id,
                details={"reason": "DEVICE_TOKEN_INVALID_OR_REVOKED", "client_ip": client_ip},
                commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Enrolled workstation device token is required for this examination centre",
            )

    fp_hash = cbt_service.compute_client_fingerprint_hash(
        request.headers.get("user-agent", ""),
        request.headers.get("x-client-fingerprint", ""),
    )
    try:
        cand, raw_token = cbt_service.login_candidate(
            db,
            assignment_public_id=payload.assignment_public_id,
            centre_code=payload.centre_code,
            roll_number=payload.roll_number,
            passcode=payload.passcode,
            client_ip=client_ip,
            client_fingerprint_hash=fp_hash,
            device_id=bound_device.id if bound_device is not None else None,
        )
        if bound_device is not None and raw_device_token:
            response.set_cookie(
                key=settings.device_cookie_name,
                value=raw_device_token.strip(),
                max_age=settings.candidate_session_ttl_seconds,
                httponly=True,
                secure=settings.cookie_secure,
                samesite=settings.cookie_samesite,
                path="/",
            )
        response.set_cookie(
            key=settings.candidate_cookie_name,
            value=raw_token,
            max_age=settings.candidate_session_ttl_seconds,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=settings.cookie_samesite,
            path="/",
        )
        state = cbt_service.get_candidate_exam_state(db, cand=cand)
        return CandidateExamStateOut(**state)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/logout")
def candidate_logout(
    response: Response,
    ctx: tuple[ExamCandidate, CandidateSession] = Depends(get_current_candidate_session),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    settings = get_settings()
    cand, sess = ctx
    sess.is_active = False
    sess.invalidated_at = utc_now()
    sess.invalidated_reason = "Candidate logout"
    cbt_service.mark_candidate_disconnected(db, candidate_public_id=cand.public_id)
    db.commit()
    response.delete_cookie(
        key=settings.candidate_cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    return {"message": "Candidate logged out"}


@router.get("/me", response_model=CandidateExamStateOut)
def get_candidate_state(
    ctx: tuple[ExamCandidate, CandidateSession] = Depends(get_current_candidate_session),
    db: Session = Depends(get_db),
) -> CandidateExamStateOut:
    cand, _sess = ctx
    try:
        state = cbt_service.get_candidate_exam_state(db, cand=cand)
        return CandidateExamStateOut(**state)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/questions/{question_index}", response_model=CandidateQuestionOut)
def deliver_single_question(
    question_index: int,
    ctx: tuple[ExamCandidate, CandidateSession] = Depends(get_current_candidate_session),
    db: Session = Depends(get_db),
) -> CandidateQuestionOut:
    cand, _sess = ctx
    try:
        q = cbt_service.get_candidate_question(
            db, cand=cand, question_index=question_index
        )
        return CandidateQuestionOut(
            question_index=int(q["question_index"]),  # type: ignore[arg-type]
            total_questions=int(q["total_questions"]),  # type: ignore[arg-type]
            question_ref=str(q["question_ref"]),
            topic_name=str(q["topic_name"]),
            text=str(q["text"]),
            options=[ShuffledOptionOut(**opt) for opt in q["options"]],  # type: ignore[arg-type]
            selected_slot_index=q["selected_slot_index"],  # type: ignore[arg-type]
            revision=int(q["revision"]),  # type: ignore[arg-type]
            server_utc=q["server_utc"],  # type: ignore[arg-type]
            deadline_at=q["deadline_at"],  # type: ignore[arg-type]
            remaining_seconds=int(q["remaining_seconds"]),  # type: ignore[arg-type]
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/answers", response_model=CandidateSaveAnswerOut)
def autosave_answer(
    payload: CandidateSaveAnswerRequest,
    ctx: tuple[ExamCandidate, CandidateSession] = Depends(get_current_candidate_session),
    db: Session = Depends(get_db),
) -> CandidateSaveAnswerOut:
    cand, _sess = ctx
    try:
        res = cbt_service.save_candidate_answer(
            db,
            cand=cand,
            question_index=payload.question_index,
            question_ref=payload.question_ref,
            selected_slot_index=payload.selected_slot_index,
            revision=payload.revision,
            client_request_id=payload.client_request_id,
        )
        return CandidateSaveAnswerOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/submit", response_model=CandidateSubmitOut)
def submit_exam(
    payload: CandidateSubmitRequest,
    ctx: tuple[ExamCandidate, CandidateSession] = Depends(get_current_candidate_session),
    db: Session = Depends(get_db),
) -> CandidateSubmitOut:
    cand, _sess = ctx
    try:
        res = cbt_service.submit_candidate_exam(
            db, cand=cand, client_request_id=payload.client_request_id
        )
        return CandidateSubmitOut(**res)  # type: ignore[arg-type]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
