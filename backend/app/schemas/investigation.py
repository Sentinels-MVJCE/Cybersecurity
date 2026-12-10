"""Pydantic schemas for ExamShield Leak Detection and Investigation (Admin-only)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import EvidenceType, InvestigationConfidence, InvestigationStatus


class DetectLeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    suspected_text: str = Field(min_length=5, max_length=5000)
    suspected_options: list[str] = Field(default_factory=list, max_length=4)
    question_position: int | None = Field(default=None, ge=1, le=500)
    threshold: float | None = Field(default=None, gt=0.0, le=1.0)
    open_case_if_missing: bool = True

    @field_validator("suspected_text")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("suspected_text must contain at least 5 non-whitespace characters")
        return cleaned

    @field_validator("suspected_options")
    @classmethod
    def _clean_options(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v and v.strip()]
        if values and len(cleaned) > 4:
            raise ValueError("At most 4 suspected_options may be provided")
        return cleaned


class InvestigationTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: InvestigationStatus
    reason: str | None = Field(default=None, max_length=1000)
    confidence: InvestigationConfidence | None = None
    suspected_source: str | None = Field(default=None, max_length=255)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None

    @field_validator("suspected_source")
    @classmethod
    def _clean_source(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None


class InvestigationNoteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note_kind: str = Field(default="GENERAL", min_length=2, max_length=32)
    body: str = Field(min_length=3, max_length=4000)
    confidence: InvestigationConfidence | None = None

    @field_validator("note_kind")
    @classmethod
    def _validate_kind(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned not in {"GENERAL", "SUPPORTING", "CONTRADICTING", "FINDING"}:
            raise ValueError("note_kind must be GENERAL, SUPPORTING, CONTRADICTING, or FINDING")
        return cleaned

    @field_validator("body")
    @classmethod
    def _clean_body(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Note body must be at least 3 characters")
        return cleaned


class EvidenceUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_type: EvidenceType
    title: str = Field(min_length=2, max_length=200)
    filename: str | None = Field(default=None, max_length=255)
    content_b64: str | None = Field(default=None, max_length=20_000_000)
    text_content: str | None = Field(default=None, max_length=100_000)
    external_url: str | None = Field(default=None, max_length=1000)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Evidence title must be at least 2 characters")
        return cleaned


class CandidateMatchIndicatorOut(BaseModel):
    candidate_public_id: str
    roll_number: str
    assignment_public_id: str
    centre_code: str
    label: str = "SUSPECTED_SOURCE"
    matched_question_position: bool | None = None


class InvestigationMatchOut(BaseModel):
    public_id: str
    question_public_id: str
    topic_name: str
    difficulty: str
    paper_public_ids: list[str]
    match_method: str
    similarity_score: float
    threshold_used: float
    version_number: int | None = None
    version_fingerprint_status: str
    candidate_match_count: int | None = None
    candidate_pool_count: int | None = None
    weak_indicator_note: str | None = None
    matched_candidates: list[CandidateMatchIndicatorOut] = Field(default_factory=list)
    indicator_label: str = "SUSPECTED_SOURCE"
    disclaimer: str = "Suspected, not proven"
    created_at: datetime


class InvestigationEvidenceOut(BaseModel):
    public_id: str
    evidence_type: EvidenceType
    title: str
    original_filename: str | None = None
    mime_type: str | None = None
    size_bytes: int
    sha256_hex: str
    external_url: str | None = None
    encrypted_at_rest: bool
    uploaded_by_username: str
    created_at: datetime


class InvestigationNoteOut(BaseModel):
    public_id: str
    note_kind: str
    body: str
    confidence: InvestigationConfidence | None = None
    author_username: str
    created_at: datetime


class InvestigationStatusHistoryOut(BaseModel):
    public_id: str
    from_status: InvestigationStatus | None = None
    to_status: InvestigationStatus
    reason: str | None = None
    changed_by_username: str
    changed_at: datetime


class ProvenanceActorOut(BaseModel):
    activity_type: str
    username: str
    created_via: str | None = None
    acting_session_id: str | None = None
    source_ip: str | None = None
    device_fingerprint: str | None = None
    timestamp: datetime | None = None
    status: str = "AVAILABLE"


class QuestionVersionProvenanceOut(BaseModel):
    version_number: int
    action: str
    author_username: str
    created_via: str
    acting_session_id: str | None = None
    source_ip: str | None = None
    device_fingerprint: str | None = None
    exact_text_sha256: str
    exact_full_sha256: str
    timestamp: datetime


class QuestionProvenanceOut(BaseModel):
    question_public_id: str
    status: str
    topic_name: str
    difficulty: str
    creator: ProvenanceActorOut
    last_editor: ProvenanceActorOut
    approver: ProvenanceActorOut
    version_history: list[QuestionVersionProvenanceOut]
    papers: list[dict[str, object]]
    centre_assignments: list[dict[str, object]]
    packages_and_distributions: list[dict[str, object]]
    candidate_recipients: list[dict[str, object]]
    share_tripwire_reports: list[dict[str, object]]
    related_audit_events: list[dict[str, object]]


class LeakInvestigationOverviewOut(BaseModel):
    total: int
    new_count: int
    needs_investigation_count: int
    under_investigation_count: int
    suspected_source_identified_count: int
    insufficient_evidence_count: int
    false_alarms_count: int
    resolved_count: int
    affected_papers_count: int
    affected_questions_count: int


class LeakInvestigationSummaryOut(BaseModel):
    public_id: str
    case_reference: str
    status: InvestigationStatus
    opened_via: str
    opened_by_username: str | None = None
    primary_question_public_id: str | None = None
    primary_paper_public_id: str | None = None
    paper_lock_status: str | None = None
    reporter_username: str | None = None
    reporter_role: str | None = None
    report_source: str | None = None
    top_match_method: str | None = None
    top_similarity_score: float | None = None
    suspected_source: str | None = None
    confidence: InvestigationConfidence | None = None
    disclaimer: str = "Suspected, not proven"
    created_at: datetime
    updated_at: datetime


class LeakInvestigationDetailOut(LeakInvestigationSummaryOut):
    leak_report: dict[str, object] | None = None
    matches: list[InvestigationMatchOut]
    evidence: list[InvestigationEvidenceOut]
    notes: list[InvestigationNoteOut]
    status_history: list[InvestigationStatusHistoryOut]
    provenance: QuestionProvenanceOut | None = None
    security_events: list[dict[str, object]]


class DetectLeakResponseOut(BaseModel):
    case_public_id: str
    case_reference: str
    threshold_used: float
    unfingerprinted_legacy_count: int
    matches: list[InvestigationMatchOut]
    evidence_recorded_public_id: str | None = None
    disclaimer: str = "Detection identifies potential sources and indicator strength; it never proves guilt."
