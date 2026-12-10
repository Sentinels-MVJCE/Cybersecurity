"""Authentication and user schemas (hiding internal database user IDs)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import UserRole


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserPublic(BaseModel):
    """Public session profile exposed to authenticated users (no internal DB ID)."""

    model_config = ConfigDict(from_attributes=True)

    username: str
    role: UserRole
    is_active: bool
    created_at: datetime
