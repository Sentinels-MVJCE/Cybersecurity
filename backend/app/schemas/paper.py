"""Examination paper generation and verification schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.question import QuestionOut


class PaperGenerateRequest(BaseModel):
    seed: int | None = Field(
        default=None,
        ge=0,
        le=2_147_483_647,
        description="Optional PRNG seed for reproducible selection",
    )


class ContributingSetterOut(BaseModel):
    setter_username: str
    question_count: int


class PaperQuestionItemOut(BaseModel):
    position: int
    question: QuestionOut


class PaperSummaryOut(BaseModel):
    id: int
    public_id: str
    unique_paper_key: str
    version_number: int = 1
    supersedes_paper_public_id: str | None = None
    supersedes_paper_key: str | None = None
    creator_username: str
    created_at: datetime
    random_seed: int
    fingerprint_sha256: str
    question_count: int
    leak_status: str = "NONE"
    is_paper_leaked: bool = False
    paper_leaked_at: datetime | None = None
    paper_leaked_by_username: str | None = None
    paper_leak_reason: str | None = None
    leaked_question_public_id: str | None = None
    leaked_setter_username: str | None = None
    leak_source: str | None = None
    recovery_status: str = "NONE"
    has_setter_limit_violation: bool = False
    setter_limit_violation_badge: str | None = None
    contributing_setters: list[ContributingSetterOut] = Field(default_factory=list)


class PaperDetailOut(BaseModel):
    id: int
    public_id: str
    unique_paper_key: str
    version_number: int = 1
    supersedes_paper_public_id: str | None = None
    supersedes_paper_key: str | None = None
    creator_username: str
    created_at: datetime
    random_seed: int
    manifest_json: str
    fingerprint_sha256: str
    leak_status: str = "NONE"
    is_paper_leaked: bool = False
    paper_leaked_at: datetime | None = None
    paper_leaked_by_username: str | None = None
    paper_leak_reason: str | None = None
    leaked_question_public_id: str | None = None
    leaked_setter_username: str | None = None
    leak_source: str | None = None
    recovery_status: str = "NONE"
    has_setter_limit_violation: bool = False
    setter_limit_violation_badge: str | None = None
    contributing_setters: list[ContributingSetterOut] = Field(default_factory=list)
    questions: list[PaperQuestionItemOut]


class PaperVerifyOut(BaseModel):
    paper_id: int
    valid: bool
    stored_fingerprint: str
    computed_fingerprint_from_manifest: str
    computed_fingerprint_from_rows: str
    manifest_matches_rows: bool
    reason: str | None
