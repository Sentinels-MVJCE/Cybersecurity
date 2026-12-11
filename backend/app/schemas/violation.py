"""Pydantic schemas for report-only Setter-Limit Violation Detector endpoints."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SetterLimitViolationOut(BaseModel):
    public_id: str
    paper_id: int
    paper_public_id: str
    unique_paper_key: str | None = None
    paper_version: int
    paper_badge: str | None = None
    setter_username: str
    violation_type: str
    question_count: int
    limit_value: int
    question_public_ids: list[str]
    detection_point: str
    severity: str
    status: str
    investigation_case_public_id: str | None = None
    investigation_case_reference: str | None = None
    details: dict[str, object] = Field(default_factory=dict)
    resolved_by_username: str | None = None
    resolution_reason: str | None = None
    resolved_at: datetime | None = None
    detected_at: datetime
    updated_at: datetime
    indicator_notice: str = (
        "Indicator only — report-only alert does not lock papers or imply proof of guilt."
    )


class ViolationResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 5:
            raise ValueError("Reason must be at least 5 non-whitespace characters")
        return cleaned


class ViolationScanResultOut(BaseModel):
    scanned_papers: int
    new_violations: int
    updated_violations: int
    cleared_violations: int
    open_violations: int
