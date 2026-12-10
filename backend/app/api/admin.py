"""Administrator routes for question review, paper generation, and fingerprint verification."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_paper_detail_out,
    to_paper_summary_out,
    to_question_out,
)
from app.core.db import get_db
from app.core.permissions import require_admin
from app.models import QuestionStatus, User, UserRole
from app.schemas.paper import (
    PaperDetailOut,
    PaperGenerateRequest,
    PaperSummaryOut,
    PaperVerifyOut,
)
from app.schemas.question import (
    PaginatedQuestionsOut,
    QuestionOut,
    RejectQuestionRequest,
    SetterSummaryOut,
)
from app.services import paper_generation_service, question_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


@router.get("/setters", response_model=list[SetterSummaryOut])
def list_setters(db: Session = Depends(get_db)) -> list[SetterSummaryOut]:
    setters = db.scalars(
        select(User)
        .where(User.role == UserRole.SETTER)
        .order_by(User.username.asc())
    ).all()
    return [SetterSummaryOut.model_validate(s) for s in setters]


@router.get("/questions", response_model=PaginatedQuestionsOut)
def list_all_questions(
    topic_id: int | None = Query(default=None, ge=1),
    setter_id: int | None = Query(default=None, ge=1),
    status_filter: QuestionStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedQuestionsOut:
    result = question_service.list_admin_questions(
        db,
        topic_id=topic_id,
        setter_id=setter_id,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return PaginatedQuestionsOut(
        items=[to_question_out(q) for q in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/questions/{question_id}", response_model=QuestionOut)
def get_question_detail(
    question_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.get_question_for_user(db, question_id, current_admin)
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/questions/{question_id}/approve", response_model=QuestionOut)
def approve_question(
    question_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.approve_question(
            db,
            question_id=question_id,
            admin=current_admin,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/questions/{question_id}/reject", response_model=QuestionOut)
def reject_question(
    question_id: int,
    payload: RejectQuestionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.reject_question(
            db,
            question_id=question_id,
            admin=current_admin,
            reason=payload.reason,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/papers/generate",
    response_model=PaperDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def generate_paper(
    payload: PaperGenerateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaperDetailOut:
    try:
        paper = paper_generation_service.generate_paper(
            db,
            created_by_user_id=current_admin.id,
            seed=payload.seed,
        )
        return to_paper_detail_out(paper)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/papers", response_model=list[PaperSummaryOut])
def list_papers(db: Session = Depends(get_db)) -> list[PaperSummaryOut]:
    papers = paper_generation_service.list_papers(db)
    return [to_paper_summary_out(p) for p in papers]


@router.get("/papers/{paper_id}", response_model=PaperDetailOut)
def get_paper_detail(
    paper_id: int,
    db: Session = Depends(get_db),
) -> PaperDetailOut:
    try:
        paper = paper_generation_service.get_paper_detail(db, paper_id)
        return to_paper_detail_out(paper)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/papers/{paper_id}/verify", response_model=PaperVerifyOut)
def verify_paper_fingerprint(
    paper_id: int,
    db: Session = Depends(get_db),
) -> PaperVerifyOut:
    try:
        result = paper_generation_service.verify_paper(db, paper_id)
        return PaperVerifyOut(
            paper_id=result.paper_id,
            valid=result.valid,
            stored_fingerprint=result.stored_fingerprint,
            computed_fingerprint_from_manifest=result.computed_fingerprint_from_manifest,
            computed_fingerprint_from_rows=result.computed_fingerprint_from_rows,
            manifest_matches_rows=result.manifest_matches_rows,
            reason=result.reason,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
