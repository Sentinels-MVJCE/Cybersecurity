"""Schemas for Phase 2 versioned generation configs, background jobs, batches, and manifests."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models import JobStatus
from app.schemas.paper import ContributingSetterOut
from app.schemas.question import QuestionOut


class GenerationConfigCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    num_papers: int = Field(ge=1, le=5000)
    questions_per_paper: int = Field(ge=1, le=500)
    topic_quotas: dict[int, int] = Field(min_length=1)
    max_per_setter: int = Field(ge=1, le=500)
    difficulty_map: dict[Literal["EASY", "MEDIUM", "HARD"], float] = Field(
        default_factory=lambda: {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}
    )
    fairness_target_spread: float = Field(gt=0.0, le=50.0, default=0.5)
    max_question_usage: int | None = Field(default=None, ge=1, le=5000)
    usage_cap_buffer: int = Field(default=2, ge=0, le=100)
    max_pairwise_overlap: int | None = Field(default=None, ge=0, le=500)
    overlap_is_hard: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Config name must be at least 2 characters")
        return cleaned

    @model_validator(mode="after")
    def validate_quotas_and_difficulties(self) -> "GenerationConfigCreateRequest":
        if any(q < 0 for q in self.topic_quotas.values()):
            raise ValueError("Topic quotas cannot be negative")
        if sum(self.topic_quotas.values()) != self.questions_per_paper:
            raise ValueError(
                f"questions_per_paper ({self.questions_per_paper}) must equal "
                f"sum of topic_quotas ({sum(self.topic_quotas.values())})"
            )
        for key in ("EASY", "MEDIUM", "HARD"):
            if key not in self.difficulty_map:
                raise ValueError(f"difficulty_map must include {key}")
        return self


class GenerationConfigOut(BaseModel):
    public_id: str
    name: str
    version: int
    is_active: bool
    num_papers: int
    questions_per_paper: int
    topic_quotas: dict[int, int]
    max_per_setter: int
    difficulty_map: dict[str, float]
    fairness_target_spread: float
    max_question_usage: int | None
    usage_cap_buffer: int
    max_pairwise_overlap: int | None
    overlap_is_hard: bool
    creator_username: str
    created_at: datetime


class BatchGenerateRequest(BaseModel):
    config_public_id: str = Field(min_length=8, max_length=64)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)


class JobStatusOut(BaseModel):
    public_id: str
    type: str
    status: JobStatus
    progress_done: int
    progress_total: int
    stage_message: str | None
    error_detail: str | None
    cancel_requested: bool
    creator_username: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    batch_public_id: str | None = None


class AbilityFairnessOut(BaseModel):
    ability: float
    min_score: float
    max_score: float
    mean_score: float
    spread: float
    target_spread: float
    target_met: bool


class OverlapStatsOut(BaseModel):
    usage_min: int
    usage_max: int
    effective_usage_cap_by_topic: dict[int, int]
    max_pairwise_overlap: int
    pairwise_limit: int | None
    overlap_is_hard: bool
    usage_cap_met: bool
    pairwise_limit_met: bool
    notes: str | None = None


class PaperBatchSummaryOut(BaseModel):
    public_id: str
    config_public_id: str
    config_version: int
    snapshot_hash: str
    seed: int
    algorithm_version: str
    idempotency_key: str
    num_papers: int
    questions_per_paper: int
    overall_fairness_target_met: bool
    fairness_explanation: str | None
    fairness_by_ability: list[AbilityFairnessOut]
    overlap_stats: OverlapStatsOut
    topic_distribution: dict[str, int]
    setter_distribution: dict[str, int]
    difficulty_distribution: dict[str, int]
    duration_ms: int
    creator_username: str
    created_at: datetime
    reused_existing: bool = False


class BatchPaperSummaryOut(BaseModel):
    public_id: str
    unique_paper_key: str
    paper_index: int | None
    version_number: int = 1
    supersedes_paper_public_id: str | None = None
    supersedes_paper_key: str | None = None
    manifest_content_hash: str
    paper_content_hash: str | None
    is_encrypted: bool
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
    expected_scores: dict[str, float]
    created_at: datetime


class BatchPaperQuestionOut(BaseModel):
    position: int
    question: QuestionOut


class BatchPaperDetailOut(BaseModel):
    public_id: str
    unique_paper_key: str
    paper_index: int | None
    version_number: int = 1
    supersedes_paper_public_id: str | None = None
    supersedes_paper_key: str | None = None
    batch_public_id: str | None
    creator_username: str
    created_at: datetime
    random_seed: int
    manifest_content_json: str
    manifest_content_hash: str
    manifest_metadata_json: str | None
    paper_content_json: str | None
    paper_content_hash: str | None
    is_encrypted: bool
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
    expected_scores: dict[str, float]
    questions: list[BatchPaperQuestionOut]


class PaperBatchDetailOut(BaseModel):
    summary: PaperBatchSummaryOut
    papers: list[BatchPaperSummaryOut]


class ExtendedPaperVerifyOut(BaseModel):
    paper_public_id: str
    valid: bool
    stored_fingerprint: str
    computed_fingerprint_from_manifest: str
    computed_fingerprint_from_rows: str
    manifest_matches_rows: bool
    manifest_content_hash: str | None = None
    computed_manifest_content_hash: str | None = None
    paper_content_hash: str | None = None
    computed_paper_content_hash: str | None = None
    reason: str | None = None


class QuestionDifficultyOverrideRequest(BaseModel):
    difficulty_value: float | None = Field(default=None, ge=-10.0, le=10.0)
