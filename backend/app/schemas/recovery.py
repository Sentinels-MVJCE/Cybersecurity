"""Pydantic schemas for Task 7: Replacement Question and Examination Recovery Workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ActiveExamRecoveryPolicy, RecoveryStatus


def _clean_reason(value: str, min_len: int = 5) -> str:
    cleaned = " ".join(value.strip().split())
    if len(cleaned) < min_len:
        raise ValueError(f"Reason must be at least {min_len} non-whitespace characters")
    return cleaned


class RecoveryRequestReplacementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    setter_username: str | None = Field(default=None, min_length=3, max_length=64)
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None


class RecoveryApproveRejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement_public_id: str = Field(min_length=8, max_length=64)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        return _clean_reason(value)


class RecoveryPackagePrepareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_exam_policy: ActiveExamRecoveryPolicy
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        return _clean_reason(value)


class RecoveryRegenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    regeneration_mode: Literal["MINIMAL_CHANGE", "FULL"] = "MINIMAL_CHANGE"


class SetterReplacementRequestOut(BaseModel):
    """Setter-safe replacement assignment view: zero confidential leak/reporter/audit details."""

    public_id: str
    recovery_case_public_id: str
    recovery_case_reference: str
    compromised_question_public_id: str
    topic_id: int
    topic_name: str
    required_difficulty: str
    note: str | None = None
    status: str
    created_at: datetime
    fulfilled_at: datetime | None = None


class RecoveryHistoryOut(BaseModel):
    public_id: str
    from_status: str | None = None
    to_status: str
    actor_username: str
    reason: str | None = None
    details: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class RecoveryOverviewOut(BaseModel):
    total: int
    recovery_required: int
    awaiting_replacement: int
    pending_approval: int
    rejected_replacements: int
    awaiting_regeneration: int
    regeneration_failures: int
    awaiting_packaging: int
    ready_for_release: int
    recovered: int


class RecoveryCaseSummaryOut(BaseModel):
    public_id: str
    case_reference: str
    investigation_public_id: str | None = None
    investigation_reference: str | None = None
    compromised_question_public_id: str
    compromised_question_version: int | None = None
    compromised_question_security_status: str
    topic_id: int
    topic_name: str
    difficulty: str
    original_setter_username: str
    affected_paper_public_id: str
    affected_paper_unique_key: str | None = None
    affected_paper_version: int
    regenerated_paper_public_id: str | None = None
    regenerated_paper_unique_key: str | None = None
    regenerated_paper_version: int | None = None
    regeneration_mode: str | None = None
    fallback_reason: str | None = None
    approved_replacement_public_id: str | None = None
    assigned_admin_username: str | None = None
    recovery_status: RecoveryStatus
    active_exam_policy: ActiveExamRecoveryPolicy
    policy_reason: str | None = None
    validation_passed: bool | None = None
    failure_reason: str | None = None
    affected_assignments_count: int
    package_statuses: list[str] = Field(default_factory=list)
    latest_release_public_id: str | None = None
    created_at: datetime
    updated_at: datetime
    recovered_at: datetime | None = None


class RecoveryCaseDetailOut(RecoveryCaseSummaryOut):
    validation_report: dict[str, object] | None = None
    affected_assignments: list[dict[str, object]] = Field(default_factory=list)
    package_snapshots: list[dict[str, object]] = Field(default_factory=list)
    candidate_replacements: list[dict[str, object]] = Field(default_factory=list)
    setter_requests: list[SetterReplacementRequestOut] = Field(default_factory=list)
    history: list[RecoveryHistoryOut] = Field(default_factory=list)
    audit_events: list[dict[str, object]] = Field(default_factory=list)
