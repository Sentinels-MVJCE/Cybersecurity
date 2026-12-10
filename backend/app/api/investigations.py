"""Admin-only API routes for ExamShield Leak Detection and Investigation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import SessionContext, get_session_context, require_admin
from app.models import InvestigationStatus, User
from app.schemas.investigation import (
    DetectLeakRequest,
    DetectLeakResponseOut,
    EvidenceUploadRequest,
    InvestigationEvidenceOut,
    InvestigationNoteCreateRequest,
    InvestigationNoteOut,
    InvestigationTransitionRequest,
    LeakInvestigationDetailOut,
    LeakInvestigationOverviewOut,
    LeakInvestigationSummaryOut,
    QuestionProvenanceOut,
)
from app.schemas.quarantine import ConfirmLeakRequest, ConfirmLeakResponseOut
from app.services import investigation_service, quarantine_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin/investigations",
    tags=["admin-investigations"],
    dependencies=[Depends(require_admin)],
)


@router.get("/overview", response_model=LeakInvestigationOverviewOut)
def get_investigation_overview(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakInvestigationOverviewOut:
    try:
        return LeakInvestigationOverviewOut(
            **investigation_service.get_overview_stats(db)
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/cases", response_model=list[LeakInvestigationSummaryOut])
def list_investigation_cases(
    status_filter: InvestigationStatus | None = Query(default=None, alias="status"),
    question_public_id: str | None = Query(default=None),
    paper_public_id: str | None = Query(default=None),
    reporter: str | None = Query(default=None),
    method: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[LeakInvestigationSummaryOut]:
    try:
        rows = investigation_service.list_cases(
            db,
            status_filter=status_filter,
            question_public_id=question_public_id,
            paper_public_id=paper_public_id,
            reporter=reporter,
            method=method,
            date_from=date_from,
        )
        return [LeakInvestigationSummaryOut(**row) for row in rows]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/cases/{case_public_id}", response_model=LeakInvestigationDetailOut)
def get_investigation_case_detail(
    case_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakInvestigationDetailOut:
    try:
        detail = investigation_service.get_case_detail(
            db, case_public_id=case_public_id
        )
        return LeakInvestigationDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/detect", response_model=DetectLeakResponseOut)
def run_leak_detection(
    payload: DetectLeakRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> DetectLeakResponseOut:
    try:
        result = investigation_service.run_leak_detection(
            db,
            suspected_text=payload.suspected_text,
            suspected_options=payload.suspected_options,
            question_position=payload.question_position,
            threshold=payload.threshold,
            case_public_id=payload.case_public_id,
            open_case_if_missing=payload.open_case_if_missing,
            actor=current_admin,
        )
        return DetectLeakResponseOut(**result)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/cases/{case_public_id}/transition",
    response_model=LeakInvestigationDetailOut,
)
def transition_investigation_case(
    case_public_id: str,
    payload: InvestigationTransitionRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LeakInvestigationDetailOut:
    try:
        investigation_service.transition_case_status(
            db,
            case_public_id=case_public_id,
            target_status=payload.target_status,
            reason=payload.reason,
            confidence=payload.confidence,
            suspected_source=payload.suspected_source,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        detail = investigation_service.get_case_detail(
            db, case_public_id=case_public_id
        )
        return LeakInvestigationDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/cases/{case_public_id}/confirm-leak",
    response_model=ConfirmLeakResponseOut,
)
def confirm_leak_on_investigation_case(
    case_public_id: str,
    payload: ConfirmLeakRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ConfirmLeakResponseOut:
    try:
        res = quarantine_service.confirm_leak_on_case(
            db,
            case_public_id=case_public_id,
            disposition=payload.disposition,
            reason=payload.reason,
            question_public_id=payload.question_public_id,
            version_number=payload.version_number,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return ConfirmLeakResponseOut(**res)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/cases/{case_public_id}/notes",
    response_model=InvestigationNoteOut,
    status_code=status.HTTP_201_CREATED,
)
def add_investigation_note(
    case_public_id: str,
    payload: InvestigationNoteCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InvestigationNoteOut:
    try:
        note = investigation_service.add_case_note(
            db,
            case_public_id=case_public_id,
            note_kind=payload.note_kind,
            body=payload.body,
            confidence=payload.confidence,
            actor=current_admin,
        )
        return InvestigationNoteOut(
            public_id=note.public_id,
            note_kind=note.note_kind,
            body=note.body,
            confidence=note.confidence,
            author_username=note.author.username,
            created_at=note.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/cases/{case_public_id}/evidence",
    response_model=InvestigationEvidenceOut,
    status_code=status.HTTP_201_CREATED,
)
def upload_investigation_evidence(
    case_public_id: str,
    payload: EvidenceUploadRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InvestigationEvidenceOut:
    try:
        ev = investigation_service.add_case_evidence(
            db,
            case_public_id=case_public_id,
            evidence_type=payload.evidence_type,
            title=payload.title,
            filename=payload.filename,
            content_b64=payload.content_b64,
            text_content=payload.text_content,
            external_url=payload.external_url,
            actor=current_admin,
        )
        return InvestigationEvidenceOut(
            public_id=ev.public_id,
            evidence_type=ev.evidence_type,
            title=ev.title,
            original_filename=ev.original_filename,
            mime_type=ev.mime_type,
            size_bytes=ev.size_bytes,
            sha256_hex=ev.sha256_hex,
            external_url=ev.external_url,
            encrypted_at_rest=bool(ev.storage_rel_path),
            uploaded_by_username=ev.uploader.username,
            created_at=ev.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/cases/{case_public_id}/evidence/{evidence_public_id}/download")
def download_investigation_evidence(
    case_public_id: str,
    evidence_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    try:
        raw_bytes, dl_name, mime = investigation_service.download_case_evidence(
            db,
            case_public_id=case_public_id,
            evidence_public_id=evidence_public_id,
            actor=current_admin,
        )
        safe_name = dl_name.replace('"', "").replace("\r", "").replace("\n", "")
        return Response(
            content=raw_bytes,
            media_type=mime,
            headers={
                "Content-Disposition": f'attachment; filename="{safe_name}"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get(
    "/provenance/questions/{question_public_id}",
    response_model=QuestionProvenanceOut,
)
def get_question_provenance(
    question_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionProvenanceOut:
    try:
        prov = investigation_service.get_question_provenance(
            db, question_public_id=question_public_id
        )
        return QuestionProvenanceOut(**prov)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
