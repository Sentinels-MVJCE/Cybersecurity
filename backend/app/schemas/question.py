"""Question bank validation and response schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import Difficulty, QuestionStatus


def _clean_text(value: str) -> str:
    return value.strip()


def _option_key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


class TopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class SetterSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str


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


class QuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    setter_id: int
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
    reviewed_by: int | None
    reviewer_username: str | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    created_at: datetime
    updated_at: datetime


class PaginatedQuestionsOut(BaseModel):
    items: list[QuestionOut]
    total: int
    page: int
    page_size: int
    total_pages: int
