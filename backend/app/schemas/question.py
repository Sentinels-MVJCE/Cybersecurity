"""Question bank, topic management, and setter management schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import Difficulty, QuestionSecurityStatus, QuestionStatus


def _clean_text(value: str) -> str:
    return value.strip()


def _collapse_spaces(value: str) -> str:
    return " ".join(value.strip().split())


def _option_key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


class TopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    is_active: bool


class TopicAdminOut(BaseModel):
    id: int
    name: str
    is_active: bool
    question_count: int
    created_by_username: str | None
    created_at: datetime


class TopicCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)

    @field_validator("name")
    @classmethod
    def validate_topic_name(cls, value: str) -> str:
        cleaned = _collapse_spaces(value)
        if len(cleaned) < 2:
            raise ValueError("Topic name must be at least 2 non-whitespace characters")
        if len(cleaned) > 100:
            raise ValueError("Topic name must not exceed 100 characters")
        return cleaned


class TopicUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _collapse_spaces(value)
        if len(cleaned) < 2:
            raise ValueError("Topic name must be at least 2 non-whitespace characters")
        if len(cleaned) > 100:
            raise ValueError("Topic name must not exceed 100 characters")
        return cleaned


class SetterSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    is_active: bool
    created_at: datetime


class SetterCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", cleaned):
            raise ValueError(
                "Username must be 3-64 characters using letters, digits, '.', '-', or '_'"
            )
        return cleaned


class SetterStatusUpdateRequest(BaseModel):
    is_active: bool


class QuestionPayload(BaseModel):
    topic_id: int = Field(gt=0)
    difficulty: Difficulty
    text: str = Field(min_length=10, max_length=2000)
    option_a: str = Field(min_length=1, max_length=500)
    option_b: str = Field(min_length=1, max_length=500)
    option_c: str = Field(min_length=1, max_length=500)
    option_d: str = Field(min_length=1, max_length=500)
    correct_option: Literal["A", "B", "C", "D"]

    @field_validator("text")
    @classmethod
    def validate_question_text(cls, value: str) -> str:
        cleaned = _clean_text(value)
        if len(cleaned) < 10:
            raise ValueError("Question text must be at least 10 non-whitespace characters")
        if len(cleaned) > 2000:
            raise ValueError("Question text must not exceed 2000 characters")
        return cleaned

    @field_validator("option_a", "option_b", "option_c", "option_d")
    @classmethod
    def validate_option(cls, value: str) -> str:
        cleaned = _clean_text(value)
        if not cleaned:
            raise ValueError("Option must not be empty")
        if len(cleaned) > 500:
            raise ValueError("Option must not exceed 500 characters")
        return cleaned

    @model_validator(mode="after")
    def validate_distinct_options(self) -> "QuestionPayload":
        options = [self.option_a, self.option_b, self.option_c, self.option_d]
        normalized = [_option_key(opt) for opt in options]
        if len(set(normalized)) != 4:
            raise ValueError("All four answer options must be distinct")
        return self


class QuestionCreate(QuestionPayload):
    """Payload for setter question submission."""

    replaces_question_id: int | None = Field(default=None, gt=0)
    replaces_question_public_id: str | None = Field(default=None, min_length=8, max_length=64)
    recovery_case_public_id: str | None = Field(default=None, min_length=8, max_length=64)


class QuestionUpdate(QuestionPayload):
    """Payload for setter question revision while PENDING or REJECTED."""


class RejectQuestionRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Rejection reason must be at least 3 non-whitespace characters")
        return cleaned


class SetterQuestionOut(BaseModel):
    """Question view for Setters: strictly omits internal Question ID and Setter ID."""

    public_id: str
    setter_username: str
    topic_id: int
    topic_name: str
    difficulty: Difficulty
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_option: str
    status: QuestionStatus
    rejection_reason: str | None
    replaces_question_public_id: str | None = None
    recovery_case_public_id: str | None = None
    replacement_workflow_status: str | None = None
    security_status: QuestionSecurityStatus = QuestionSecurityStatus.ACTIVE
    security_restriction_message: str | None = None
    created_at: datetime
    updated_at: datetime


class PaginatedSetterQuestionsOut(BaseModel):
    items: list[SetterQuestionOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class QuestionOut(BaseModel):
    """Admin view of a question (omits internal user DB IDs)."""

    id: int
    public_id: str
    setter_username: str
    topic_id: int
    topic_name: str
    difficulty: Difficulty
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_option: str
    status: QuestionStatus
    normalized_hash: str
    reviewer_username: str | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    replaces_question_id: int | None = None
    replaces_question_public_id: str | None = None
    recovery_case_public_id: str | None = None
    replacement_workflow_status: str | None = None
    security_status: QuestionSecurityStatus = QuestionSecurityStatus.ACTIVE
    quarantined_at: datetime | None = None
    quarantine_reason: str | None = None
    permanently_blocked_at: datetime | None = None
    duplicate_flag_status: str = "NONE"
    duplicate_flag_details_json: str | None = None
    author_username: str | None = None
    acting_session_id: str | None = None
    source_ip: str | None = None
    device_fingerprint: str | None = None
    created_via: str = "SETTER"
    created_at: datetime
    updated_at: datetime


class PaginatedQuestionsOut(BaseModel):
    items: list[QuestionOut]
    total: int
    page: int
    page_size: int
    total_pages: int
