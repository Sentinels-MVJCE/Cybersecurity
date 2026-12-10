"""Pydantic schemas for Leak-Response Lock reporting, manual lock, and admin unlock workflows."""

from __future__ import annotations

from datetime import datetime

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


class LeakUnlockResultOut(BaseModel):
    report_public_id: str
    status: LeakReportStatus
    regenerated_paper_public_ids: list[str]
    repackaged_package_public_ids: list[str]
    requires_fresh_phase3c_release: bool = True
    resolution_reason: str
