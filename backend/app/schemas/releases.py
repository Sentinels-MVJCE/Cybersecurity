"""Pydantic schemas for Phase 3C centre authorization codes and secure release workflows."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import AuthCodeStatus, ReleaseStatus
from app.schemas.centres import sanitize_structured_text


class AuthCodeProvisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str = Field(min_length=8, max_length=64)
    ttl_seconds: int | None = Field(default=None, ge=60, le=604800)


class CentreAuthCodeOut(BaseModel):
    public_id: str
    assignment_public_id: str
    centre_public_id: str
    centre_code: str
    session_public_id: str
    session_title: str
    package_public_id: str
    package_version: int
    format_version: str
    status: AuthCodeStatus
    expires_at: datetime
    created_by_username: str
    created_at: datetime
    used_at: datetime | None = None
    used_by_username: str | None = None
    revoked_at: datetime | None = None
    revoked_by_username: str | None = None
    revoke_reason: str | None = None


class CentreAuthCodeProvisionOut(BaseModel):
    auth_code_record: CentreAuthCodeOut
    raw_authorization_code: str
    one_time_notice: str


class AuthCodeRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="reason", min_len=3, max_len=500)


class ValidateAuthCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str = Field(min_length=8, max_length=64)
    authorization_code: str = Field(min_length=12, max_length=256)


class ReleaseCustodianShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    assignment_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    share: str = Field(min_length=10, max_length=512)


class ReleaseTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    assignment_public_id: str | None = Field(default=None, min_length=8, max_length=64)


class ReleaseActionReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="reason", min_len=3, max_len=500)


class CustodianApprovalSlotOut(BaseModel):
    custodian_username: str
    share_index: int
    approved_at: datetime


class ReleaseVerificationSummaryItemOut(BaseModel):
    name: str
    status: str
    detail: str
    checked_at: str


class AssignmentReleaseOut(BaseModel):
    public_id: str
    assignment_public_id: str
    centre_public_id: str
    centre_code: str
    centre_name: str
    session_public_id: str
    session_title: str
    start_utc: datetime
    end_utc: datetime
    timezone: str
    package_public_id: str | None = None
    package_version: int | None = None
    package_status: str | None = None
    status: ReleaseStatus
    required_threshold: int
    approvals_collected: int
    in_memory_shares_present: int
    in_memory_plaintext_active: bool
    approvals: list[CustodianApprovalSlotOut]
    current_user_is_custodian: bool
    current_user_has_approved: bool
    initiated_by_username: str | None = None
    initiated_at: datetime | None = None
    code_verified_at: datetime | None = None
    verified_at: datetime | None = None
    authorized_at: datetime | None = None
    decrypted_at: datetime | None = None
    expires_at: datetime | None = None
    revocation_check_status: str | None = None
    deployment_mode: str
    verification_checks: list[ReleaseVerificationSummaryItemOut]
    failure_reason: str | None = None
    revoked_by_username: str | None = None
    revoked_at: datetime | None = None
    revoke_reason: str | None = None
    created_at: datetime
    updated_at: datetime
