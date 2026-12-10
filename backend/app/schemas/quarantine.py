"""Pydantic schemas for ExamShield Compromised Question Blocking and Quarantine (Task 6)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import QuestionSecurityStatus, QuestionStatus


def _clean_reason_value(value: str, min_len: int = 5) -> str:
    cleaned = " ".join(value.strip().split())
    if len(cleaned) < min_len:
        raise ValueError(f"Reason must be at least {min_len} non-whitespace characters")
    return cleaned


class ConfirmLeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disposition: Literal["QUARANTINED", "PERMANENTLY_BLOCKED"]
    reason: str = Field(min_length=5, max_length=1000)
    question_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    version_number: int | None = Field(default=None, ge=1)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        return _clean_reason_value(value)


class WrittenReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        return _clean_reason_value(value)


class AffectedPaperOut(BaseModel):
    public_id: str
    paper_id: int
    paper_public_id: str
    question_version_number: int | None = None
    paper_state_snapshot: str
    paper_leak_status: str
    package_revoked_count: int
    package_statuses: list[str]
    release_statuses: list[str]
    identified_at: datetime


class ConfirmLeakResponseOut(BaseModel):
    question_public_id: str
    version_number: int | None = None
    version_fingerprint_status: str
    topic_name: str
    original_setter_username: str
    investigation_reference: str
    case_public_id: str
    security_status: QuestionSecurityStatus
    affected_papers: list[AffectedPaperOut]
    confirmed_at: datetime
    approving_admin_username: str
    reason: str
    idempotent_replay: bool = False


class CompromisedHistoryOut(BaseModel):
    public_id: str
    previous_status: str
    new_status: str
    actor_username: str
    investigation_public_id: str | None = None
    investigation_reference: str | None = None
    paper_public_id: str | None = None
    reason: str
    created_at: datetime


class DuplicateFlagDetailOut(BaseModel):
    status: str
    matches: list[dict[str, object]] = Field(default_factory=list)
    cleared_by_username: str | None = None
    cleared_at: datetime | None = None
    clear_reason: str | None = None


class ReplacementLinkOut(BaseModel):
    public_id: str
    status: QuestionStatus
    security_status: QuestionSecurityStatus
    setter_username: str
    topic_name: str
    difficulty: str
    duplicate_flag_status: str
    duplicate_flag_details: DuplicateFlagDetailOut | None = None
    reviewer_username: str | None = None
    reviewed_at: datetime | None = None
    replacement_approval_reason: str | None = None
    rejection_reason: str | None = None
    created_at: datetime


class CompromisedOverviewOut(BaseModel):
    suspected_count: int
    quarantined_count: int
    permanently_blocked_count: int
    replaced_count: int
    pending_replacements_count: int
    flagged_duplicates_count: int
    affected_papers_count: int


class CompromisedQuestionSummaryOut(BaseModel):
    question_public_id: str
    topic_id: int
    topic_name: str
    difficulty: str
    setter_username: str
    latest_version_number: int | None = None
    version_fingerprint_status: str
    investigation_public_id: str | None = None
    investigation_reference: str | None = None
    question_status: QuestionStatus
    security_status: QuestionSecurityStatus
    quarantined_at: datetime | None = None
    approving_admin_username: str | None = None
    quarantine_reason: str | None = None
    permanently_blocked_at: datetime | None = None
    permanently_blocked_by_username: str | None = None
    replacement_status: str
    pending_replacements_count: int
    affected_papers_count: int
    duplicate_flag_status: str


class CompromisedQuestionDetailOut(CompromisedQuestionSummaryOut):
    provenance: dict[str, object]
    investigations: list[dict[str, object]]
    evidence_references: list[dict[str, object]]
    affected_papers: list[AffectedPaperOut]
    status_history: list[CompromisedHistoryOut]
    replacements: list[ReplacementLinkOut]
    related_audit_events: list[dict[str, object]]
    quarantine_limitation_notice: str


class SetterQuestionAvailabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_public_id: str | None = Field(default=None, max_length=64)


class SetterQuestionAvailabilityOut(BaseModel):
    question_public_id: str
    security_status: QuestionSecurityStatus
    eligible: bool
    message: str | None = None
