"""Schemas for AES-GCM distribution, Shamir 3-of-5 release, and audit logs."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models import DistributionStatus, KeySessionStatus


class PaperDistributionCreateRequest(BaseModel):
    paper_id: int = Field(gt=0)
    centre_code: str = Field(min_length=2, max_length=32)


class PaperDistributionOut(BaseModel):
    distribution_uid: str
    paper_id: int
    centre_code: str
    centre_name: str
    status: DistributionStatus
    watermark_sha256: str
    created_by_username: str
    released_by_username: str | None
    created_at: datetime
    released_at: datetime | None
    active_session_uid: str | None = None
    shares_collected: int = 0
    required_threshold: int = 3
    total_custodians: int = 5


class KeyCustodianSummaryOut(BaseModel):
    username: str
    is_active: bool


class KeyCustodianRosterOut(BaseModel):
    initialized: bool
    threshold: int
    total_shares: int
    custodians: list[KeyCustodianSummaryOut]


class KeyReleaseSessionCreateRequest(BaseModel):
    distribution_uid: str = Field(min_length=8, max_length=64)


class KeyShareContributeRequest(BaseModel):
    share: str = Field(min_length=10, max_length=512)


class KeyReleaseSessionOut(BaseModel):
    session_uid: str
    distribution_uid: str
    paper_id: int
    centre_code: str
    status: KeySessionStatus
    required_threshold: int
    total_custodians: int
    shares_collected: int
    threshold_reached: bool
    contributed_by: list[str]
    current_user_is_custodian: bool
    current_user_has_contributed: bool
    initiated_by_username: str
    created_at: datetime
    authorized_at: datetime | None
    released_at: datetime | None


class ReconstructReleaseOut(BaseModel):
    session_uid: str
    distribution_uid: str
    status: DistributionStatus
    paper_id: int
    centre_code: str
    watermark_sha256: str
    verified_manifest_sha256: str
    question_count: int


class AuditLogOut(BaseModel):
    event_type: str
    actor_username: str
    target_type: str
    target_ref: str
    details_json: str
    prev_hash: str
    event_hash: str
    created_at: datetime


class PaginatedAuditLogsOut(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    chain_valid: bool
