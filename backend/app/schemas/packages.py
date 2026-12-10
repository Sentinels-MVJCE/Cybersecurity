"""Pydantic schemas for Phase 3B encrypted exam packages, downloads, verification, and readiness."""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import (
    PackageDownloadStatus,
    PackageStatus,
    ReadinessStatus,
    VerificationMode,
    VerificationOutcome,
)
from app.schemas.centres import sanitize_structured_text

CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


class PackageGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    force_regenerate: bool = False
    regenerate_reason: str | None = Field(default=None, max_length=500)

    @field_validator("regenerate_reason")
    @classmethod
    def _val_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = CONTROL_CHARS_RE.sub("", value).strip()
        if not stripped:
            return None
        return sanitize_structured_text(
            stripped, field_label="regenerate_reason", min_len=3, max_len=500
        )


class PackageRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)
    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="reason", min_len=3, max_len=500
        )


class PackageDownloadStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    max_chunks: int | None = Field(default=None, ge=1, le=10000)


class PackageDownloadResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    max_chunks: int | None = Field(default=None, ge=1, le=10000)


class PackageVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    target: str = Field(default="centre", pattern="^(centre|central)$")


class PackageReadinessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_public_id: str | None = Field(default=None, min_length=8, max_length=64)


class SigningKeyOut(BaseModel):
    key_id: str
    algorithm: str
    public_key_b64: str
    public_key_sha256: str
    is_active: bool
    created_at: datetime
    retired_at: datetime | None = None


class PackageDownloadOut(BaseModel):
    public_id: str
    package_public_id: str
    centre_code: str
    centre_name: str
    status: PackageDownloadStatus
    etag: str
    total_bytes: int
    bytes_downloaded: int
    chunk_size: int
    total_chunks: int
    verified_chunks: int
    progress_percent: float
    centre_storage_path: str | None = None
    error_detail: str | None = None
    started_by_username: str
    started_at: datetime
    completed_at: datetime | None = None
    updated_at: datetime


class VerificationCheckItemOut(BaseModel):
    name: str
    status: str  # PASS | FAIL | NOT CHECKED
    detail: str
    checked_at: str


class PackageVerificationOut(BaseModel):
    public_id: str
    package_public_id: str
    mode: VerificationMode
    overall_status: VerificationOutcome
    failure_reason: str | None = None
    checks: list[VerificationCheckItemOut]
    verified_by_username: str
    verified_at: datetime


class ReadinessCheckItemOut(BaseModel):
    name: str
    status: str  # PASS | FAIL | NOT CHECKED
    detail: str
    checked_at: str


class PackageReadinessOut(BaseModel):
    public_id: str
    assignment_public_id: str
    package_public_id: str | None = None
    package_version: int | None = None
    status: ReadinessStatus
    is_valid: bool
    invalidation_reason: str | None = None
    checks: list[ReadinessCheckItemOut]
    checked_by_username: str
    checked_at: datetime


class ExamPackageSummaryOut(BaseModel):
    public_id: str
    assignment_public_id: str
    centre_public_id: str
    centre_code: str
    centre_name: str
    session_public_id: str
    session_title: str
    exam_date: str
    paper_public_id: str
    paper_index: int | None = None
    batch_public_id: str
    version: int
    is_current: bool
    status: PackageStatus
    format_version: str
    size_bytes: int
    chunk_size: int
    file_sha256_prefix: str | None = None
    content_sha256_prefix: str | None = None
    manifest_sha256_prefix: str | None = None
    signing_key_id: str | None = None
    recipient_key_ref: str | None = None
    latest_download_status: PackageDownloadStatus | None = None
    latest_verification_status: VerificationOutcome | None = None
    latest_readiness_status: ReadinessStatus | None = None
    latest_readiness_valid: bool | None = None
    revoke_reason: str | None = None
    revoked_by_username: str | None = None
    revoked_at: datetime | None = None
    created_by_username: str
    created_at: datetime
    updated_at: datetime
    reused_existing: bool = False


class ExamPackageDetailOut(ExamPackageSummaryOut):
    file_sha256: str | None = None
    content_sha256: str | None = None
    manifest_sha256: str | None = None
    manifest_json: str | None = None
    wrapped_key_ref: str | None = None
    source_paper_content_hash: str
    source_manifest_hash: str
    central_storage_path: str | None = None
    error_detail: str | None = None
    latest_download: PackageDownloadOut | None = None
    latest_verification: PackageVerificationOut | None = None
    latest_readiness: PackageReadinessOut | None = None


class PaginatedExamPackagesOut(BaseModel):
    items: list[ExamPackageSummaryOut]
    total: int
    page: int
    page_size: int
    total_pages: int
