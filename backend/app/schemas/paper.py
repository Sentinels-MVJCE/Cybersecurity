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


class PaperQuestionItemOut(BaseModel):
    position: int
    question: QuestionOut


class PaperSummaryOut(BaseModel):
    id: int
    created_by: int
    creator_username: str
    created_at: datetime
    random_seed: int
    fingerprint_sha256: str
    question_count: int


class PaperDetailOut(BaseModel):
    id: int
    created_by: int
    creator_username: str
    created_at: datetime
    random_seed: int
    manifest_json: str
    fingerprint_sha256: str
    questions: list[PaperQuestionItemOut]


class PaperVerifyOut(BaseModel):
    paper_id: int
    valid: bool
    stored_fingerprint: str
    computed_fingerprint_from_manifest: str
    computed_fingerprint_from_rows: str
    manifest_matches_rows: bool
    reason: str | None
