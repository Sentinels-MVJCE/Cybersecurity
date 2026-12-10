"""Pydantic schemas and schedule/policy validators for Phase 3A-1 Exam Sessions & Assignments."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import AssignmentStatus
from app.schemas.centres import sanitize_structured_text

CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_AVAILABLE_ZONES = available_timezones()


def validate_iana_timezone(value: str) -> str:
    """Validate that value is a real IANA timezone name present in tzdata."""
    cleaned = CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("timezone must be a valid IANA timezone name (1-64 chars)")
    if cleaned not in _AVAILABLE_ZONES and cleaned != "UTC":
        raise ValueError(f"Unknown or non-IANA timezone: '{cleaned}'")
    # Verify ZoneInfo can instantiate it
    ZoneInfo(cleaned)
    return cleaned


def ensure_aware_utc(dt: datetime, field_label: str) -> datetime:
    """Ensure datetime is timezone-aware and normalize to UTC with seconds precision."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_label} must include an explicit timezone offset or 'Z'")
    return dt.astimezone(timezone.utc).replace(microsecond=0)


class ReleasePolicySchema(BaseModel):
    """Validated optional release policy configuration attached to an assignment."""

    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=500)
    early_unlock_minutes: int | None = Field(default=None, ge=0, le=120)
    require_dual_custody: bool = True
    allow_late_entry_minutes: int | None = Field(default=None, ge=0, le=60)

    @field_validator("notes")
    @classmethod
    def _val_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = CONTROL_CHARS_RE.sub("", value).strip()
        if not stripped:
            return None
        return sanitize_structured_text(
            stripped, field_label="release_policy.notes", min_len=1, max_len=500
        )


class ExamSessionCreateRequest(BaseModel):
    """Atomic creation request: one ExamSession plus N paper assignments for one active centre."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=200)
    exam_date: date
    start_utc: datetime
    end_utc: datetime
    timezone: str = Field(min_length=1, max_length=64)
    duration_minutes: int = Field(ge=1, le=1440)
    batch_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str = Field(min_length=8, max_length=64)
    paper_public_ids: list[str] = Field(min_length=1, max_length=100)
    release_policy: ReleasePolicySchema | None = None

    @field_validator("title")
    @classmethod
    def _val_title(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="title", min_len=3, max_len=200
        )

    @field_validator("timezone")
    @classmethod
    def _val_tz(cls, value: str) -> str:
        return validate_iana_timezone(value)

    @field_validator("start_utc")
    @classmethod
    def _val_start(cls, value: datetime) -> datetime:
        return ensure_aware_utc(value, "start_utc")

    @field_validator("end_utc")
    @classmethod
    def _val_end(cls, value: datetime) -> datetime:
        return ensure_aware_utc(value, "end_utc")

    @model_validator(mode="after")
    def _validate_schedule_window(self) -> "ExamSessionCreateRequest":
        validate_schedule_consistency(
            exam_date=self.exam_date,
            start_utc=self.start_utc,
            end_utc=self.end_utc,
            timezone_name=self.timezone,
            duration_minutes=self.duration_minutes,
        )
        return self


def validate_schedule_consistency(
    *,
    exam_date: date,
    start_utc: datetime,
    end_utc: datetime,
    timezone_name: str,
    duration_minutes: int,
) -> None:
    """Enforce UTC window, exact elapsed duration (DST-safe), and local exam_date match."""
    if end_utc <= start_utc:
        raise ValueError("end_utc must be strictly after start_utc")

    elapsed_seconds = int((end_utc - start_utc).total_seconds())
    if elapsed_seconds % 60 != 0:
        raise ValueError("end_utc - start_utc must be a whole number of minutes")

    actual_minutes = elapsed_seconds // 60
    if actual_minutes != duration_minutes:
        raise ValueError(
            f"duration_minutes ({duration_minutes}) does not match elapsed UTC window ({actual_minutes} minutes)"
        )

    local_start_date = start_utc.astimezone(ZoneInfo(timezone_name)).date()
    if local_start_date != exam_date:
        raise ValueError(
            f"exam_date ({exam_date.isoformat()}) does not match start_utc local date "
            f"({local_start_date.isoformat()}) in timezone '{timezone_name}'"
        )


class AddSessionAssignmentsRequest(BaseModel):
    """Add 1..N paper assignments to an existing ExamSession for one active centre."""

    model_config = ConfigDict(extra="forbid")

    batch_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str = Field(min_length=8, max_length=64)
    paper_public_ids: list[str] = Field(min_length=1, max_length=100)
    release_policy: ReleasePolicySchema | None = None


class ExamSessionUpdateRequest(BaseModel):
    """Update an ExamSession's title and/or schedule."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=200)
    exam_date: date | None = None
    start_utc: datetime | None = None
    end_utc: datetime | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)

    @field_validator("title")
    @classmethod
    def _val_title(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(value, field_label="title", min_len=3, max_len=200)
            if value is not None
            else None
        )

    @field_validator("timezone")
    @classmethod
    def _val_tz(cls, value: str | None) -> str | None:
        return validate_iana_timezone(value) if value is not None else None

    @field_validator("start_utc")
    @classmethod
    def _val_start(cls, value: datetime | None) -> datetime | None:
        return ensure_aware_utc(value, "start_utc") if value is not None else None

    @field_validator("end_utc")
    @classmethod
    def _val_end(cls, value: datetime | None) -> datetime | None:
        return ensure_aware_utc(value, "end_utc") if value is not None else None


class AssignmentUpdateRequest(BaseModel):
    """Edit editable fields of an assignment (only valid in DRAFT or SCHEDULED)."""

    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    release_policy: ReleasePolicySchema | None = None
    clear_release_policy: bool = False
    session: ExamSessionUpdateRequest | None = None


class AssignmentTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: AssignmentStatus
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = CONTROL_CHARS_RE.sub("", value).strip()
        if not stripped:
            return None
        return sanitize_structured_text(
            stripped, field_label="reason", min_len=3, max_len=500
        )


class AssignmentCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = CONTROL_CHARS_RE.sub("", value).strip()
        if not stripped:
            return None
        return sanitize_structured_text(
            stripped, field_label="reason", min_len=3, max_len=500
        )


class AssignmentRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="reason", min_len=3, max_len=500
        )


# --- Response Schemas (Opaque Public IDs Only, Zero Answer Keys) ---


class EligibleBatchOut(BaseModel):
    public_id: str
    config_public_id: str
    config_name: str
    config_version: int
    seed: int
    num_papers: int
    questions_per_paper: int
    job_status: str
    creator_username: str
    created_at: datetime


class EligibleBatchPaperOut(BaseModel):
    public_id: str
    paper_index: int | None
    manifest_content_hash: str
    paper_content_hash: str
    is_encrypted: bool
    created_at: datetime


class ExamSessionSummaryOut(BaseModel):
    public_id: str
    title: str
    exam_date: date
    start_utc: datetime
    end_utc: datetime
    timezone: str
    duration_minutes: int
    assignment_count: int = 0
    created_by_username: str
    created_at: datetime
    updated_at: datetime


class AssignmentStatusHistoryOut(BaseModel):
    from_status: AssignmentStatus | None
    to_status: AssignmentStatus
    actor_username: str
    reason: str | None
    changed_at: datetime


class AssignmentCentreRefOut(BaseModel):
    public_id: str
    centre_code: str
    name: str
    city: str
    state: str
    country: str
    is_active: bool


class AssignmentSummaryOut(BaseModel):
    public_id: str
    status: AssignmentStatus
    exam_session: ExamSessionSummaryOut
    centre: AssignmentCentreRefOut
    batch_public_id: str
    paper_public_id: str
    paper_index: int | None
    paper_content_hash_snapshot: str
    manifest_hash_snapshot: str
    release_policy: dict[str, Any] | None = None
    created_by_username: str
    updated_by_username: str | None = None
    revoked_by_username: str | None = None
    revoked_at: datetime | None = None
    revoke_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class AssignmentDetailOut(AssignmentSummaryOut):
    history: list[AssignmentStatusHistoryOut] = Field(default_factory=list)


class ExamSessionWithAssignmentsOut(BaseModel):
    session: ExamSessionSummaryOut
    assignments: list[AssignmentDetailOut]


class PaginatedAssignmentsOut(BaseModel):
    items: list[AssignmentSummaryOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class PaginatedExamSessionsOut(BaseModel):
    items: list[ExamSessionSummaryOut]
    total: int
    page: int
    page_size: int
    total_pages: int
