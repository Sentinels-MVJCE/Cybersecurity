"""Report-only Setter-Limit Violation Detector & Admin-Proxy Signal Evaluator.

Strictly non-blocking: detects and reports direct over-limit papers (> max_per_setter)
and indirect ADMIN_STEPUP proxy additions from setter sessions (MATCHES_SETTER_SESSION)
as "QP LEAKED (SUSPECTED)" without ever locking papers, wiping memory, revoking packages,
or interrupting candidate CBT delivery/autosave/submission.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.core.permissions import SessionContext
from app.models import (
    AuditLog,
    CentreExamAssignment,
    CreatedVia,
    ExamSessionStatus,
    InvestigationStatus,
    LeakInvestigationCase,
    LeakInvestigationStatusHistory,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    SetterLimitViolation,
    StepupScopeType,
    User,
    UserRole,
    UserSession,
)
from app.models.entities import new_uuid, utc_now
from app.security.audit import record_audit_event
from app.services import stepup_service
from app.services.exceptions import (
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
)

logger = logging.getLogger(__name__)

QP_LEAKED_BADGE = "QP LEAKED (SUSPECTED)"
VIOLATION_TYPE_DIRECT = "DIRECT_SETTER_LIMIT"
VIOLATION_TYPE_PROXY = "SETTER_LIMIT_SUSPECTED_PROXY"
VALID_PUBLIC_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")


def _generate_case_reference(db: Session) -> str:
    year = utc_now().year
    base = int(db.scalar(select(func.count(LeakInvestigationCase.id))) or 0) + 1
    for offset in range(100):
        candidate = f"INV-{year}-{base + offset:04d}"
        exists = db.scalar(
            select(LeakInvestigationCase.id).where(
                LeakInvestigationCase.case_reference == candidate
            )
        )
        if exists is None:
            return candidate
    return f"INV-{year}-{new_uuid()[:8].upper()}"


def _effective_setter_limit_for_paper(paper: Paper) -> int:
    if paper.batch is not None and paper.batch.config is not None:
        return int(paper.batch.config.max_per_setter)
    return stepup_service.DEFAULT_SETTER_LIMIT_PER_PAPER


def _clean_reason(reason: str) -> str:
    cleaned = " ".join(reason.strip().split())
    if len(cleaned) < 5:
        raise FieldValidationError(
            "reason",
            "Resolution requires a written reason of at least 5 non-whitespace characters",
        )
    return cleaned


def _sync_paper_violation_badge(db: Session, paper: Paper) -> None:
    """Keep paper badge 'QP LEAKED (SUSPECTED)' active iff an OPEN or ACKNOWLEDGED violation exists."""
    db.flush()
    active_count = int(
        db.scalar(
            select(func.count())
            .select_from(SetterLimitViolation)
            .where(
                SetterLimitViolation.paper_id == paper.id,
                SetterLimitViolation.status.in_(("OPEN", "ACKNOWLEDGED")),
            )
        )
        or 0
    )
    if active_count > 0:
        paper.has_setter_limit_violation = True
        paper.setter_limit_violation_badge = QP_LEAKED_BADGE
    else:
        paper.has_setter_limit_violation = False
        paper.setter_limit_violation_badge = None


def _ensure_investigation_case_for_violation(
    db: Session,
    *,
    paper: Paper,
    anchor_question: Question,
    setter_username: str,
    violation_type: str,
) -> LeakInvestigationCase:
    """Reuse or create ONE NEEDS_INVESTIGATION Task 5 case for (paper, question/setter-limit incident)."""
    existing = db.scalar(
        select(LeakInvestigationCase)
        .where(
            LeakInvestigationCase.primary_paper_id == paper.id,
            LeakInvestigationCase.status.notin_(
                (InvestigationStatus.RESOLVED, InvestigationStatus.FALSE_ALARM)
            ),
            LeakInvestigationCase.opened_via == "SETTER_LIMIT_DETECTOR",
        )
        .order_by(LeakInvestigationCase.id.asc())
        .limit(1)
    )
    if existing is None:
        existing = db.scalar(
            select(LeakInvestigationCase)
            .where(
                LeakInvestigationCase.primary_paper_id == paper.id,
                LeakInvestigationCase.primary_question_id == anchor_question.id,
                LeakInvestigationCase.status.notin_(
                    (InvestigationStatus.RESOLVED, InvestigationStatus.FALSE_ALARM)
                ),
            )
            .order_by(LeakInvestigationCase.id.asc())
            .limit(1)
        )
    if existing is not None:
        if existing.status == InvestigationStatus.NEW:
            existing.status = InvestigationStatus.NEEDS_INVESTIGATION
            existing.updated_at = utc_now()
        return existing

    now = utc_now()
    case = LeakInvestigationCase(
        public_id=new_uuid(),
        case_reference=_generate_case_reference(db),
        leak_report_id=None,
        primary_question_id=anchor_question.id,
        primary_paper_id=paper.id,
        status=InvestigationStatus.NEEDS_INVESTIGATION,
        opened_via="SETTER_LIMIT_DETECTOR",
        opened_by=None,
        suspected_source=None,
        created_at=now,
        updated_at=now,
    )
    db.add(case)
    db.flush()

    db.add(
        LeakInvestigationStatusHistory(
            public_id=new_uuid(),
            case_id=case.id,
            from_status=None,
            to_status=InvestigationStatus.NEEDS_INVESTIGATION,
            reason=(
                f"Report-only setter-limit indicator ({violation_type}) detected on paper "
                f"{paper.public_id} involving setter '{setter_username}' (needs investigation)"
            ),
            changed_by=None,
            changed_at=now,
        )
    )
    record_audit_event(
        db,
        event_type="INVESTIGATION_CASE_OPENED",
        actor_user_id=None,
        actor_username="system",
        target_type="INVESTIGATION_CASE",
        target_ref=case.public_id,
        details={
            "case_public_id": case.public_id,
            "case_reference": case.case_reference,
            "paper_public_id": paper.public_id,
            "question_public_id": anchor_question.public_id,
            "setter_username": setter_username,
            "opened_via": "SETTER_LIMIT_DETECTOR",
            "initial_status": InvestigationStatus.NEEDS_INVESTIGATION.value,
            "investigation_flag": "NEEDS_INVESTIGATION",
        },
    )
    return case


def _upsert_violation_record(
    db: Session,
    *,
    paper: Paper,
    paper_version: int,
    setter_id: int | None,
    setter_username: str,
    violation_type: str,
    question_count: int,
    limit_value: int,
    question_public_ids: list[str],
    anchor_question: Question,
    detection_point: str,
    severity: str,
    extra_details: dict[str, object] | None = None,
) -> tuple[SetterLimitViolation, bool]:
    """Create or update an open violation idempotently per (paper, setter, paper_version, violation_type)."""
    now = utc_now()
    sorted_q_pubs = sorted(set(question_public_ids))

    existing_open = db.scalar(
        select(SetterLimitViolation).where(
            SetterLimitViolation.paper_id == paper.id,
            SetterLimitViolation.setter_username == setter_username,
            SetterLimitViolation.paper_version == paper_version,
            SetterLimitViolation.violation_type == violation_type,
            SetterLimitViolation.status == "OPEN",
        )
    )
    if existing_open is not None:
        existing_open.question_count = question_count
        existing_open.limit_value = limit_value
        existing_open.question_public_ids_json = json.dumps(sorted_q_pubs)
        existing_open.detection_point = detection_point
        existing_open.severity = severity
        existing_open.details_json = json.dumps(extra_details or {}, sort_keys=True)
        existing_open.updated_at = now
        return existing_open, False

    # Avoid spamming a new duplicate record if already ACKNOWLEDGED / FALSE_ALARM at same or higher count
    existing_handled = db.scalar(
        select(SetterLimitViolation)
        .where(
            SetterLimitViolation.paper_id == paper.id,
            SetterLimitViolation.setter_username == setter_username,
            SetterLimitViolation.paper_version == paper_version,
            SetterLimitViolation.violation_type == violation_type,
            SetterLimitViolation.status.in_(("ACKNOWLEDGED", "FALSE_ALARM")),
        )
        .order_by(SetterLimitViolation.id.desc())
        .limit(1)
    )
    if existing_handled is not None and question_count <= existing_handled.question_count:
        return existing_handled, False

    inv_case = _ensure_investigation_case_for_violation(
        db,
        paper=paper,
        anchor_question=anchor_question,
        setter_username=setter_username,
        violation_type=violation_type,
    )

    rec = SetterLimitViolation(
        public_id=new_uuid(),
        paper_id=paper.id,
        paper_public_id=paper.public_id,
        paper_version=paper_version,
        setter_id=setter_id,
        setter_username=setter_username,
        violation_type=violation_type,
        question_count=question_count,
        limit_value=limit_value,
        question_public_ids_json=json.dumps(sorted_q_pubs),
        detection_point=detection_point,
        severity=severity,
        status="OPEN",
        investigation_case_id=inv_case.id,
        investigation_case_public_id=inv_case.public_id,
        investigation_case_reference=inv_case.case_reference,
        details_json=json.dumps(extra_details or {}, sort_keys=True),
        detected_at=now,
        updated_at=now,
    )
    db.add(rec)
    db.flush()

    record_audit_event(
        db,
        event_type="SETTER_LIMIT_VIOLATION_DETECTED",
        actor_user_id=None,
        actor_username="system",
        target_type="PAPER",
        target_ref=paper.public_id,
        details={
            "violation_public_id": rec.public_id,
            "reason_code": violation_type,
            "violation_type": violation_type,
            "paper_public_id": paper.public_id,
            "unique_paper_key": paper.unique_paper_key,
            "paper_version": paper_version,
            "setter_username": setter_username,
            "count": question_count,
            "limit": limit_value,
            "question_public_ids": sorted_q_pubs,
            "detection_point": detection_point,
            "severity": severity,
            "case_public_id": inv_case.public_id,
            "case_reference": inv_case.case_reference,
            "investigation_flag": "NEEDS_INVESTIGATION",
            "report_only": True,
            "timestamp": now.isoformat(),
        },
    )
    return rec, True


def _clear_violation_if_resolved(
    db: Session,
    *,
    violation: SetterLimitViolation,
    paper: Paper,
    current_count: int,
    limit_value: int,
    detection_point: str,
) -> None:
    now = utc_now()
    violation.status = "CLEARED"
    violation.question_count = current_count
    violation.resolved_by = None
    violation.resolved_by_username = "system"
    violation.resolution_reason = (
        f"Resolved automatically at {detection_point}: count {current_count}/{limit_value}"
    )
    violation.resolved_at = now
    violation.updated_at = now

    record_audit_event(
        db,
        event_type="SETTER_LIMIT_VIOLATION_CLEARED",
        actor_user_id=None,
        actor_username="system",
        target_type="PAPER",
        target_ref=paper.public_id,
        details={
            "violation_public_id": violation.public_id,
            "violation_type": violation.violation_type,
            "paper_public_id": paper.public_id,
            "paper_version": violation.paper_version,
            "setter_username": violation.setter_username,
            "count": current_count,
            "limit": limit_value,
            "detection_point": detection_point,
            "timestamp": now.isoformat(),
        },
    )


def detect_violations_for_paper(
    db: Session,
    *,
    paper_id: int,
    detection_point: str,
) -> dict[str, int]:
    """Evaluate direct per-setter limits and ADMIN_STEPUP proxy signals for one paper (report-only)."""
    settings = get_settings()
    paper = db.scalar(
        select(Paper)
        .options(
            joinedload(Paper.batch).joinedload(PaperBatch.config),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.setter),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.author),
        )
        .where(Paper.id == paper_id)
    )
    if paper is None:
        return {"new_violations": 0, "updated_violations": 0, "cleared_violations": 0}

    paper_ver = int(getattr(paper, "version_number", 1) or 1)
    limit_val = _effective_setter_limit_for_paper(paper)

    # Group questions per effective setter (author_user_id falling back to setter_id)
    direct_by_setter: dict[str, tuple[int, list[Question]]] = {}
    stepup_questions: list[Question] = []

    for pq in sorted(paper.paper_questions, key=lambda item: item.position):
        q = pq.question
        if q is None:
            continue
        eff_user = q.author if q.author is not None else q.setter
        eff_uid = int(q.author_user_id or q.setter_id)
        eff_uname = eff_user.username if eff_user is not None else f"user-{eff_uid}"

        entry = direct_by_setter.get(eff_uname)
        if entry is None:
            direct_by_setter[eff_uname] = (eff_uid, [q])
        else:
            entry[1].append(q)

        if getattr(q, "created_via", CreatedVia.SETTER) == CreatedVia.ADMIN_STEPUP:
            stepup_questions.append(q)

    new_count = 0
    updated_count = 0
    cleared_count = 0

    # 1. Direct per-setter violation evaluation
    active_direct_setters: set[str] = set()
    for uname, (uid, q_list) in sorted(direct_by_setter.items()):
        q_cnt = len(q_list)
        if q_cnt > limit_val:
            active_direct_setters.add(uname)
            _rec, created = _upsert_violation_record(
                db,
                paper=paper,
                paper_version=paper_ver,
                setter_id=uid,
                setter_username=uname,
                violation_type=VIOLATION_TYPE_DIRECT,
                question_count=q_cnt,
                limit_value=limit_val,
                question_public_ids=[q.public_id for q in q_list],
                anchor_question=q_list[0],
                detection_point=detection_point,
                severity="HIGH",
                extra_details={
                    "indicator_notice": "Indicator only — not proof of leak or guilt",
                },
            )
            if created:
                new_count += 1
            else:
                updated_count += 1

    # Clear previously OPEN direct violations that fell back within <= limit
    open_direct_rows = list(
        db.scalars(
            select(SetterLimitViolation).where(
                SetterLimitViolation.paper_id == paper.id,
                SetterLimitViolation.paper_version == paper_ver,
                SetterLimitViolation.violation_type == VIOLATION_TYPE_DIRECT,
                SetterLimitViolation.status == "OPEN",
            )
        ).all()
    )
    for row in open_direct_rows:
        if row.setter_username not in active_direct_setters:
            curr_entry = direct_by_setter.get(row.setter_username)
            curr_cnt = len(curr_entry[1]) if curr_entry else 0
            _clear_violation_if_resolved(
                db,
                violation=row,
                paper=paper,
                current_count=curr_cnt,
                limit_value=limit_val,
                detection_point=detection_point,
            )
            cleared_count += 1

    # 2. Indirect ADMIN_STEPUP proxy detection (reusing MATCHES_SETTER_SESSION semantics)
    proxy_by_setter: dict[str, tuple[int, list[Question], list[str]]] = {}
    if stepup_questions:
        setter_sessions = list(
            db.scalars(
                select(UserSession)
                .options(joinedload(UserSession.user))
                .where(UserSession.role == UserRole.SETTER)
                .order_by(UserSession.id.desc())
            )
            .unique()
            .all()
        )
        lookback_delta = timedelta(days=settings.anomaly_setter_lookback_days)
        for q_adm in stepup_questions:
            q_ts = stepup_service._ensure_utc(q_adm.created_at)
            for ss in setter_sessions:
                ss_ts = stepup_service._ensure_utc(ss.created_at)
                if q_ts is not None and ss_ts is not None:
                    if ss_ts < (q_ts - lookback_delta):
                        continue
                ip_match = bool(q_adm.source_ip and ss.source_ip and q_adm.source_ip == ss.source_ip)
                fp_match = bool(
                    q_adm.device_fingerprint
                    and ss.device_fingerprint
                    and q_adm.device_fingerprint == ss.device_fingerprint
                )
                if ip_match or fp_match:
                    ss_user = ss.user
                    if ss_user is None:
                        continue
                    s_uname = ss_user.username
                    existing_proxy = proxy_by_setter.get(s_uname)
                    if existing_proxy is None:
                        proxy_by_setter[s_uname] = (
                            ss_user.id,
                            [q_adm],
                            [ss.public_id],
                        )
                    else:
                        if q_adm not in existing_proxy[1]:
                            existing_proxy[1].append(q_adm)
                        if ss.public_id not in existing_proxy[2]:
                            existing_proxy[2].append(ss.public_id)

    active_proxy_setters: set[str] = set()
    for s_uname, (s_uid, proxy_qs, matched_sess_ids) in sorted(proxy_by_setter.items()):
        active_proxy_setters.add(s_uname)
        direct_qs = direct_by_setter.get(s_uname, (s_uid, []))[1]
        combined_qs = direct_qs + [q for q in proxy_qs if q not in direct_qs]
        combined_cnt = len(combined_qs)
        severity = "HIGH" if combined_cnt > limit_val else "MEDIUM"
        _rec, created = _upsert_violation_record(
            db,
            paper=paper,
            paper_version=paper_ver,
            setter_id=s_uid,
            setter_username=s_uname,
            violation_type=VIOLATION_TYPE_PROXY,
            question_count=combined_cnt,
            limit_value=limit_val,
            question_public_ids=[q.public_id for q in combined_qs],
            anchor_question=proxy_qs[0],
            detection_point=detection_point,
            severity=severity,
            extra_details={
                "signal": "MATCHES_SETTER_SESSION",
                "proxy_question_public_ids": [q.public_id for q in proxy_qs],
                "matched_setter_session_ids": matched_sess_ids,
                "direct_count": len(direct_qs),
                "proxy_count": len(proxy_qs),
                "indicator_notice": (
                    "ADMIN_STEPUP additions matched setter device/IP; attributed to admin at insert "
                    "time — investigative indicator only, not proof of guilt"
                ),
            },
        )
        if created:
            new_count += 1
        else:
            updated_count += 1

    open_proxy_rows = list(
        db.scalars(
            select(SetterLimitViolation).where(
                SetterLimitViolation.paper_id == paper.id,
                SetterLimitViolation.paper_version == paper_ver,
                SetterLimitViolation.violation_type == VIOLATION_TYPE_PROXY,
                SetterLimitViolation.status == "OPEN",
            )
        ).all()
    )
    for row in open_proxy_rows:
        if row.setter_username not in active_proxy_setters:
            curr_cnt = len(direct_by_setter.get(row.setter_username, (0, []))[1])
            _clear_violation_if_resolved(
                db,
                violation=row,
                paper=paper,
                current_count=curr_cnt,
                limit_value=limit_val,
                detection_point=detection_point,
            )
            cleared_count += 1

    _sync_paper_violation_badge(db, paper)
    return {
        "new_violations": new_count,
        "updated_violations": updated_count,
        "cleared_violations": cleared_count,
    }


def detect_violations_for_paper_safe(paper_id: int, detection_point: str) -> None:
    """Post-commit non-blocking hook: never throws, delays, or rolls back caller transactions."""
    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            detect_violations_for_paper(db, paper_id=paper_id, detection_point=detection_point)
            db.commit()
    except Exception as exc:
        logger.exception(
            "Setter-limit violation post-commit hook failed (paper_id=%s, point=%s)",
            paper_id,
            detection_point,
        )
        try:
            session_factory = get_session_factory()
            with session_factory() as err_db:
                record_audit_event(
                    err_db,
                    event_type="VIOLATION_DETECTOR_FAILED",
                    actor_user_id=None,
                    actor_username="system",
                    target_type="PAPER",
                    target_ref=str(paper_id),
                    details={
                        "paper_id": paper_id,
                        "detection_point": detection_point,
                        "error_type": type(exc).__name__,
                        "reason_code": "VIOLATION_DETECTOR_FAILED",
                        "investigation_flag": "NEEDS_INVESTIGATION",
                    },
                    commit=True,
                )
        except Exception:
            pass


def detect_violations_for_papers_containing_question_safe(
    question_id: int, detection_point: str
) -> None:
    """Post-commit non-blocking hook evaluating all non-superseded papers containing question_id."""
    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            paper_ids = list(
                db.scalars(
                    select(Paper.id)
                    .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
                    .where(
                        PaperQuestion.question_id == question_id,
                        Paper.recovery_status != "SUPERSEDED",
                    )
                ).all()
            )
        for pid in paper_ids:
            detect_violations_for_paper_safe(int(pid), detection_point)
    except Exception as exc:
        logger.exception(
            "Question-paper violation scan lookup failed (question_id=%s, point=%s): %s",
            question_id,
            detection_point,
            type(exc).__name__,
        )


def scan_all_non_completed_papers(
    db: Session,
    *,
    detection_point: str = "SCHEDULED_RESCAN",
) -> dict[str, int]:
    """Scan all non-superseded papers whose exam sessions are not exclusively COMPLETED."""
    papers = list(
        db.scalars(
            select(Paper)
            .where(Paper.recovery_status != "SUPERSEDED")
            .order_by(Paper.id.asc())
        ).all()
    )
    scanned = 0
    new_v = 0
    updated_v = 0
    cleared_v = 0

    for paper in papers:
        session_statuses = list(
            db.scalars(
                select(CentreExamAssignment.exam_session_id)
                .where(CentreExamAssignment.paper_id == paper.id)
            ).all()
        )
        if session_statuses:
            non_completed_exists = (
                db.scalar(
                    select(CentreExamAssignment.id)
                    .join(CentreExamAssignment.exam_session)
                    .where(
                        CentreExamAssignment.paper_id == paper.id,
                        CentreExamAssignment.exam_session.has(
                            status=ExamSessionStatus.COMPLETED
                        ).is_(False),
                    )
                    .limit(1)
                )
                is not None
            )
            if not non_completed_exists:
                continue

        res = detect_violations_for_paper(
            db, paper_id=paper.id, detection_point=detection_point
        )
        scanned += 1
        new_v += res["new_violations"]
        updated_v += res["updated_violations"]
        cleared_v += res["cleared_violations"]

    db.commit()
    open_v = int(
        db.scalar(
            select(func.count())
            .select_from(SetterLimitViolation)
            .where(SetterLimitViolation.status == "OPEN")
        )
        or 0
    )
    return {
        "scanned_papers": scanned,
        "new_violations": new_v,
        "updated_violations": updated_v,
        "cleared_violations": cleared_v,
        "open_violations": open_v,
    }


def run_scheduled_violation_scan_safe() -> None:
    """Thread-safe wrapper for periodic background re-scans."""
    try:
        session_factory = get_session_factory()
        with session_factory() as db:
            scan_all_non_completed_papers(db, detection_point="SCHEDULED_RESCAN")
    except Exception as exc:
        logger.exception("Scheduled violation rescan failed: %s", type(exc).__name__)
        try:
            session_factory = get_session_factory()
            with session_factory() as err_db:
                record_audit_event(
                    err_db,
                    event_type="VIOLATION_DETECTOR_FAILED",
                    actor_user_id=None,
                    actor_username="system",
                    target_type="SYSTEM",
                    target_ref="SCHEDULED_RESCAN",
                    details={
                        "detection_point": "SCHEDULED_RESCAN",
                        "error_type": type(exc).__name__,
                        "reason_code": "VIOLATION_DETECTOR_FAILED",
                        "investigation_flag": "NEEDS_INVESTIGATION",
                    },
                    commit=True,
                )
        except Exception:
            pass


def _validate_public_ref(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not VALID_PUBLIC_ID_RE.fullmatch(cleaned):
        raise FieldValidationError(field_name, f"Invalid {field_name} format")
    return cleaned


def list_violations(
    db: Session,
    *,
    status_filter: str | None = None,
    violation_type: str | None = None,
    paper_public_id: str | None = None,
    setter_username: str | None = None,
    limit: int = 100,
) -> list[SetterLimitViolation]:
    stmt = (
        select(SetterLimitViolation)
        .options(joinedload(SetterLimitViolation.paper))
        .order_by(SetterLimitViolation.detected_at.desc(), SetterLimitViolation.id.desc())
        .limit(limit)
    )
    if status_filter:
        clean_st = status_filter.strip().upper()
        if clean_st not in {"OPEN", "ACKNOWLEDGED", "FALSE_ALARM", "CLEARED"}:
            raise FieldValidationError("status", "Invalid violation status filter")
        stmt = stmt.where(SetterLimitViolation.status == clean_st)
    if violation_type:
        clean_vt = violation_type.strip().upper()
        if clean_vt not in {VIOLATION_TYPE_DIRECT, VIOLATION_TYPE_PROXY}:
            raise FieldValidationError("violation_type", "Invalid violation_type filter")
        stmt = stmt.where(SetterLimitViolation.violation_type == clean_vt)
    clean_paper = _validate_public_ref(paper_public_id, "paper_public_id")
    if clean_paper:
        stmt = stmt.where(SetterLimitViolation.paper_public_id == clean_paper)
    clean_setter = _validate_public_ref(setter_username, "setter_username")
    if clean_setter:
        stmt = stmt.where(SetterLimitViolation.setter_username == clean_setter)
    return list(db.scalars(stmt).unique().all())


def get_violation_detail(db: Session, *, violation_public_id: str) -> SetterLimitViolation:
    clean_id = _validate_public_ref(violation_public_id, "violation_public_id")
    if not clean_id:
        raise NotFoundError("Violation record not found")
    row = db.scalar(
        select(SetterLimitViolation)
        .options(joinedload(SetterLimitViolation.paper))
        .where(SetterLimitViolation.public_id == clean_id)
    )
    if row is None:
        raise NotFoundError("Violation record not found")
    return row


def resolve_violation_status(
    db: Session,
    *,
    violation_public_id: str,
    target_status: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> SetterLimitViolation:
    """Admin step-up protected resolution: ACKNOWLEDGED or FALSE_ALARM with written reason."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can resolve setter-limit violations")

    target = target_status.strip().upper()
    if target not in {"ACKNOWLEDGED", "FALSE_ALARM"}:
        raise FieldValidationError("target_status", "Target status must be ACKNOWLEDGED or FALSE_ALARM")

    rec = get_violation_detail(db, violation_public_id=violation_public_id)
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=rec.public_id,
        alternate_target_ref=rec.investigation_case_public_id,
        allow_investigation_or_paper_id=rec.paper_id,
    )

    cleaned_reason = _clean_reason(reason)
    if rec.status == target:
        return rec
    if rec.status == "CLEARED":
        raise InvalidStateError("Cleared violations cannot be modified")

    now = utc_now()
    prev_status = rec.status
    rec.status = target
    rec.resolved_by = actor.id
    rec.resolved_by_username = actor.username
    rec.resolution_reason = cleaned_reason
    rec.resolved_at = now
    rec.updated_at = now

    if target == "FALSE_ALARM" and rec.investigation_case_id is not None:
        case = db.get(LeakInvestigationCase, rec.investigation_case_id)
        if case is not None and case.status not in {
            InvestigationStatus.RESOLVED,
            InvestigationStatus.FALSE_ALARM,
        }:
            other_open = int(
                db.scalar(
                    select(func.count())
                    .select_from(SetterLimitViolation)
                    .where(
                        SetterLimitViolation.investigation_case_id == case.id,
                        SetterLimitViolation.id != rec.id,
                        SetterLimitViolation.status == "OPEN",
                    )
                )
                or 0
            )
            if other_open == 0:
                prev_case = case.status
                case.status = InvestigationStatus.FALSE_ALARM
                case.resolution_summary = cleaned_reason
                case.updated_at = now
                db.add(
                    LeakInvestigationStatusHistory(
                        public_id=new_uuid(),
                        case_id=case.id,
                        from_status=prev_case,
                        to_status=InvestigationStatus.FALSE_ALARM,
                        reason=f"Violation {rec.public_id} marked FALSE_ALARM: {cleaned_reason}",
                        changed_by=actor.id,
                        changed_at=now,
                    )
                )

    paper = db.get(Paper, rec.paper_id)
    if paper is not None:
        _sync_paper_violation_badge(db, paper)

    event_name = (
        "SETTER_LIMIT_VIOLATION_ACKNOWLEDGED"
        if target == "ACKNOWLEDGED"
        else "SETTER_LIMIT_VIOLATION_FALSE_ALARM"
    )
    record_audit_event(
        db,
        event_type=event_name,
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="PAPER",
        target_ref=rec.paper_public_id,
        details={
            "violation_public_id": rec.public_id,
            "previous_status": prev_status,
            "new_status": target,
            "setter_username": rec.setter_username,
            "count": rec.question_count,
            "limit": rec.limit_value,
            "reason": cleaned_reason,
            "paper_public_id": rec.paper_public_id,
            "timestamp": now.isoformat(),
        },
    )
    db.commit()
    return get_violation_detail(db, violation_public_id=rec.public_id)
