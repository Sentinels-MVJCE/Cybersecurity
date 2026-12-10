"""Pydantic schemas for Phase 3D Offline CBT, Monitoring, Answer Keys, Backups & Sync."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import AnswerKeyReleaseStatus, CandidateStatus
from app.schemas.centres import sanitize_structured_text


class CandidateProvisionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roll_number: str = Field(min_length=2, max_length=64)
    full_name: str = Field(min_length=2, max_length=160)
    seat_label: str | None = Field(default=None, max_length=32)
    passcode: str = Field(min_length=4, max_length=64)

    @field_validator("roll_number")
    @classmethod
    def _val_roll(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="roll_number", min_len=2, max_len=64).upper()

    @field_validator("full_name")
    @classmethod
    def _val_name(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="full_name", min_len=2, max_len=160)


class RosterProvisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    centre_public_id: str = Field(min_length=8, max_length=64)
    candidates: list[CandidateProvisionItem] = Field(min_length=1, max_length=500)


class CandidateMonitorOut(BaseModel):
    public_id: str
    assignment_public_id: str
    centre_code: str
    roll_number: str
    full_name: str
    seat_label: str | None = None
    status: CandidateStatus
    has_variant: bool
    started_at: datetime | None = None
    deadline_at: datetime | None = None
    submitted_at: datetime | None = None
    last_seen_at: datetime | None = None
    save_count: int
    answered_count: int
    anomaly_count: int
    time_extension_minutes: int
    time_extension_reason: str | None = None


class CandidateTimeExtensionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extra_minutes: int = Field(ge=1, le=120)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="reason", min_len=3, max_len=500)


class CandidateVariantAuditOut(BaseModel):
    candidate_public_id: str
    assignment_public_id: str
    roll_number: str
    question_order: list[str]
    option_orders: dict[str, list[str]]
    variant_fingerprint_sha256: str
    investigative_notice: str


class CandidateLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    centre_code: str = Field(min_length=2, max_length=32)
    roll_number: str = Field(min_length=2, max_length=64)
    passcode: str = Field(min_length=4, max_length=64)


class CandidateExamStateOut(BaseModel):
    candidate_public_id: str
    assignment_public_id: str
    centre_code: str
    centre_name: str
    session_title: str
    roll_number: str
    full_name: str
    seat_label: str | None = None
    status: CandidateStatus
    total_questions: int
    answered_indices: list[int]
    current_revisions: dict[str, int]
    started_at: datetime | None = None
    deadline_at: datetime | None = None
    server_utc: datetime
    remaining_seconds: int
    submitted_at: datetime | None = None
    submission_receipt_code: str | None = None


class ShuffledOptionOut(BaseModel):
    slot_index: int
    label: str
    text: str


class CandidateQuestionOut(BaseModel):
    question_index: int
    total_questions: int
    question_ref: str
    topic_name: str
    text: str
    options: list[ShuffledOptionOut]
    selected_slot_index: int | None = None
    revision: int
    server_utc: datetime
    deadline_at: datetime
    remaining_seconds: int


class CandidateSaveAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_index: int = Field(ge=0)
    question_ref: str = Field(min_length=1, max_length=64)
    selected_slot_index: int = Field(ge=0, le=3)
    revision: int = Field(ge=1)
    client_request_id: str = Field(min_length=4, max_length=64)


class CandidateSaveAnswerOut(BaseModel):
    question_ref: str
    selected_slot_index: int
    revision: int
    client_request_id: str
    idempotent_replay: bool
    saved_at: datetime
    server_utc: datetime
    remaining_seconds: int


class CandidateSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str = Field(min_length=4, max_length=64)


class CandidateSubmitOut(BaseModel):
    candidate_public_id: str
    assignment_public_id: str
    status: CandidateStatus
    total_answered: int
    total_questions: int
    submission_digest_sha256: str
    receipt_code: str
    submitted_at: datetime
    idempotent_replay: bool


class BackupTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)


class EncryptedAnswerBackupOut(BaseModel):
    public_id: str
    assignment_public_id: str
    centre_code: str
    trigger_reason: str
    candidate_count: int
    storage_path: str
    ciphertext_sha256: str
    wrapped_key_ref: str
    created_by_label: str
    created_at: datetime


class AnswerKeyProvisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)


class AnswerKeyShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share: str = Field(min_length=10, max_length=512)


class AnswerKeyCandidateScoreOut(BaseModel):
    candidate_public_id: str
    roll_number: str
    submitted: bool
    total_answered: int
    correct_count: int
    total_questions: int


class AnswerKeyStatusOut(BaseModel):
    public_id: str
    assignment_public_id: str
    package_public_id: str
    package_version: int
    status: AnswerKeyReleaseStatus
    required_threshold: int
    approvals_collected: int
    approved_by_slots: list[dict[str, object]]
    signing_key_id: str
    recipient_key_ref: str
    key_sha256: str
    authorized_at: datetime | None = None
    decrypted_at: datetime | None = None
    scores: list[AnswerKeyCandidateScoreOut] | None = None
    created_at: datetime


class SyncExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)


class SyncImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_public_id: str = Field(min_length=8, max_length=64)
    storage_path: str | None = Field(default=None, min_length=3, max_length=255)
    bundle_json: str | None = Field(default=None, min_length=16, max_length=20_000_000)

    @model_validator(mode="after")
    def _validate_source(self) -> "SyncImportRequest":
        if not self.storage_path and not self.bundle_json:
            raise ValueError("Either storage_path or bundle_json must be provided")
        return self


class SyncBundleOut(BaseModel):
    public_id: str
    bundle_uuid: str
    assignment_public_id: str
    centre_code: str
    direction: str
    bundle_sha256: str
    signing_key_id: str
    record_counts: dict[str, int]
    storage_path: str | None = None
    status: str
    actor_username: str
    source_created_at: datetime | None = None
    conflicts_count: int = 0
    imported_audit_count: int = 0
    created_at: datetime
    replayed_existing: bool = False


class SyncConflictOut(BaseModel):
    public_id: str
    bundle_uuid: str
    assignment_public_id: str
    candidate_public_id: str
    conflict_type: str
    question_ref: str | None = None
    existing_version: dict[str, object]
    incoming_version: dict[str, object]
    resolution_status: str
    created_at: datetime


class ImportedAuditLogOut(BaseModel):
    public_id: str
    bundle_uuid: str
    assignment_public_id: str
    centre_code: str
    source_sequence: int
    event_type: str
    actor_username: str
    target_type: str
    target_ref: str
    details: dict[str, object]
    prev_hash: str
    event_hash: str
    source_created_at: datetime
    imported_at: datetime
