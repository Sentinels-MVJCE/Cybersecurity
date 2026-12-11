"""Pydantic schemas for Admin TOTP enrollment, step-up tokens, paper-edit operations, limits, and alerts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import StepupScopeType


class TotpStatusOut(BaseModel):
    enrolled: bool
    pending_confirmation: bool
    unused_recovery_codes_count: int


class TotpEnrollStartOut(BaseModel):
    otpauth_uri: str
    issuer: str
    account_name: str
    notice: str


class TotpEnrollConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    totp_code: str = Field(min_length=6, max_length=12)


class TotpEnrollConfirmOut(BaseModel):
    enabled: bool
    recovery_codes: list[str]
    one_time_notice: str


class StepupIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=32)
    recovery_code: str | None = Field(default=None, max_length=32)
    paper_ref: str | None = Field(default=None, max_length=64)
    target_ref: str | None = Field(default=None, max_length=64)
    scope_type: StepupScopeType = StepupScopeType.PAPER


class StepupIssueOut(BaseModel):
    edit_token: str
    expires_at: datetime
    ttl_seconds: int
    scope_type: StepupScopeType
    paper_public_id: str | None = None
    target_ref: str | None = None
    session_id: str


class PaperQuestionCapOut(BaseModel):
    paper_question_cap: int
    updated_by_username: str | None = None
    updated_at: datetime | None = None


class PaperQuestionCapUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_question_cap: int = Field(ge=1, le=500)


class QuestionEditHistoryOut(BaseModel):
    public_id: str
    question_public_id: str
    paper_public_id: str | None = None
    action: str
    author_username: str
    acting_session_id: str | None = None
    source_ip: str | None = None
    device_fingerprint: str | None = None
    created_via: str
    created_at: datetime


class AdminSecurityAlertOut(BaseModel):
    event_type: str
    reason_code: str
    actor_username: str
    session_id: str | None = None
    source_ip: str | None = None
    device_fingerprint: str | None = None
    target_type: str
    target_ref: str
    paper_public_id: str | None = None
    case_public_id: str | None = None
    investigation_flag: str
    created_at: datetime
