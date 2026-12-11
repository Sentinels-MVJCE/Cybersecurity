"""Pydantic schemas for Leak-Response Lock reporting, manual lock, and admin unlock workflows."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import LeakReportSource, LeakReportStatus


class LeakReportCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_public_id: str = Field(min_length=8, max_length=64)
    paper_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    source: LeakReportSource = LeakReportSource.SHARE_CLICK
    client_request_id: str = Field(min_length=3, max_length=64)
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("question_public_id", "client_request_id")
    @classmethod
    def _clean_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty")
        return cleaned

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None


class AdminManualLockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)
    client_request_id: str = Field(min_length=3, max_length=64)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 5:
            raise ValueError("Manual lock requires a written reason of at least 5 characters")
        return cleaned


class UnlockWithReplacementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement_question_public_id: str = Field(min_length=8, max_length=64)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 5:
            raise ValueError("Unlock approval requires a written reason of at least 5 characters")
        return cleaned


class UnlockFalseAlarmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 5:
            raise ValueError("False-alarm unlock requires a written reason of at least 5 characters")
        return cleaned


class BulkFalseAlarmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_public_ids: list[str] = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("report_public_ids")
    @classmethod
    def _clean_ids(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in value:
            item = raw.strip()
            if item and item not in seen:
                seen.add(item)
                cleaned.append(item)
        if not cleaned:
            raise ValueError("At least one leak report ID is required")
        return cleaned

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 5:
            raise ValueError("Bulk false-alarm unlock requires a written reason of at least 5 characters")
        return cleaned


class BulkFalseAlarmItemResultOut(BaseModel):
    report_public_id: str
    ok: bool
    status: str | None = None
    regenerated_paper_public_ids: list[str] = Field(default_factory=list)
    repackaged_package_public_ids: list[str] = Field(default_factory=list)
    requires_fresh_phase3c_release: bool = False
    error: str | None = None


class BulkFalseAlarmResultOut(BaseModel):
    total_requested: int
    succeeded_count: int
    failed_count: int
    reason: str
    results: list[BulkFalseAlarmItemResultOut]


class DecoySharePayloadOut(BaseModel):
    """Share payload containing only a neutral reference and decoy message (never question text/options/answers)."""

    title: str
    text: str
    reference_id: str
    url: str


class LeakReportOut(BaseModel):
    public_id: str
    source: LeakReportSource
    reporter_username: str
    question_public_id: str
    paper_public_id: str | None = None
    session_public_id: str | None = None
    client_request_id: str
    reason: str
    investigation_flag: str
    leak_setter_scope: str | None = None
    affected_setter_username: str | None = None
    locked_setter_questions_count: int = 0
    locked_paper_public_ids: list[str] = Field(default_factory=list)
    setter_precaution_notice: str = (
        "Security precaution — needs investigation, not proof of leak"
    )
    status: LeakReportStatus
    replacement_question_public_id: str | None = None
    resolved_by_username: str | None = None
    resolution_reason: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    idempotent_replay: bool = False
    locked_papers_count: int = 0
    revoked_packages_count: int = 0
    invalidated_releases_count: int = 0
    decoy_share: DecoySharePayloadOut | None = None


class LeakedPaperReportOut(BaseModel):
    paper_id: int
    paper_public_id: str
    unique_paper_key: str
    version_number: int = 1
    leak_status: str
    is_paper_leaked: bool
    recovery_status: str
    reporter_username: str | None = None
    leak_source: str | None = None
    leaked_question_public_id: str | None = None
    leaked_setter_username: str | None = None
    paper_leaked_at: datetime | None = None
    paper_leak_reason: str | None = None
    investigation_case_public_id: str | None = None
    investigation_case_reference: str | None = None
    investigation_flag: str = "NEEDS_INVESTIGATION"


class LeakSetterScopeOut(BaseModel):
    leak_setter_scope: Literal[
        "PAPER_ONLY",
        "SETTER_IN_AFFECTED_PAPERS",
        "SETTER_ALL_QUESTIONS",
    ]
    updated_by_username: str | None = None
    updated_at: datetime | None = None


class LeakSetterScopeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leak_setter_scope: Literal[
        "PAPER_ONLY",
        "SETTER_IN_AFFECTED_PAPERS",
        "SETTER_ALL_QUESTIONS",
    ]
    reason: str | None = Field(default=None, max_length=500)


class LeakUnlockResultOut(BaseModel):
    report_public_id: str
    status: LeakReportStatus
    regenerated_paper_public_ids: list[str]
    repackaged_package_public_ids: list[str]
    requires_fresh_phase3c_release: bool = True
    resolution_reason: str
