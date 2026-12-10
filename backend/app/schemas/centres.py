"""Pydantic schemas and input validators for Phase 3A-1 Examination Centres."""

from __future__ import annotations

import re
from datetime import datetime

import phonenumbers
from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, field_validator

CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
CENTRE_CODE_RE = re.compile(r"^[A-Z0-9_-]{2,32}$")
POSTAL_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9 -]{1,18}[A-Z0-9]$")


def sanitize_structured_text(
    value: str,
    *,
    field_label: str,
    min_len: int,
    max_len: int,
) -> str:
    """Strip control characters, collapse whitespace, and disallow HTML angle brackets."""
    no_ctrl = CONTROL_CHARS_RE.sub("", value)
    cleaned = " ".join(no_ctrl.strip().split())
    if "<" in cleaned or ">" in cleaned:
        raise ValueError(f"{field_label} cannot contain '<' or '>' characters")
    if len(cleaned) < min_len:
        raise ValueError(f"{field_label} must be at least {min_len} characters")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_label} must be at most {max_len} characters")
    return cleaned


def normalize_centre_code(value: str) -> str:
    """Normalize and validate an immutable uppercase centre code."""
    cleaned = CONTROL_CHARS_RE.sub("", value).strip().upper()
    if not CENTRE_CODE_RE.fullmatch(cleaned):
        raise ValueError(
            "centre_code must be 2-32 characters using A-Z, 0-9, '-', or '_'"
        )
    return cleaned


def validate_contact_email(value: str) -> str:
    """Validate and normalize a contact email address."""
    cleaned = CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned or len(cleaned) > 254:
        raise ValueError("contact_email must be between 1 and 254 characters")
    try:
        info = validate_email(cleaned, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError(f"Invalid contact_email: {exc}") from exc
    return info.normalized.lower()


def validate_contact_phone(value: str) -> str:
    """Validate an international phone number via phonenumbers and format as E.164."""
    cleaned = CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned or len(cleaned) > 32:
        raise ValueError("contact_phone must be between 1 and 32 characters")
    if not cleaned.startswith("+"):
        raise ValueError(
            "contact_phone must include an international country code (e.g. +919876543210)"
        )
    try:
        parsed = phonenumbers.parse(cleaned, None)
    except phonenumbers.NumberParseException as exc:
        raise ValueError("contact_phone is not a valid international phone number") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("contact_phone is not a valid phone number")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


class ExamCentreCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    centre_code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=3, max_length=160)
    address: str = Field(min_length=5, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    country: str = Field(min_length=2, max_length=100)
    postal_code: str = Field(min_length=3, max_length=20)
    contact_person: str = Field(min_length=2, max_length=120)
    contact_email: str = Field(min_length=5, max_length=254)
    contact_phone: str = Field(min_length=6, max_length=32)

    @field_validator("centre_code")
    @classmethod
    def _val_code(cls, value: str) -> str:
        return normalize_centre_code(value)

    @field_validator("name")
    @classmethod
    def _val_name(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="name", min_len=3, max_len=160)

    @field_validator("address")
    @classmethod
    def _val_address(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="address", min_len=5, max_len=255
        )

    @field_validator("city")
    @classmethod
    def _val_city(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="city", min_len=2, max_len=100)

    @field_validator("state")
    @classmethod
    def _val_state(cls, value: str) -> str:
        return sanitize_structured_text(value, field_label="state", min_len=2, max_len=100)

    @field_validator("country")
    @classmethod
    def _val_country(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="country", min_len=2, max_len=100
        )

    @field_validator("postal_code")
    @classmethod
    def _val_postal(cls, value: str) -> str:
        cleaned = " ".join(CONTROL_CHARS_RE.sub("", value).strip().upper().split())
        if not POSTAL_CODE_RE.fullmatch(cleaned):
            raise ValueError(
                "postal_code must be 3-20 alphanumeric, space, or hyphen characters"
            )
        return cleaned

    @field_validator("contact_person")
    @classmethod
    def _val_person(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="contact_person", min_len=2, max_len=120
        )

    @field_validator("contact_email")
    @classmethod
    def _val_email(cls, value: str) -> str:
        return validate_contact_email(value)

    @field_validator("contact_phone")
    @classmethod
    def _val_phone(cls, value: str) -> str:
        return validate_contact_phone(value)


class ExamCentreUpdateRequest(BaseModel):
    """Editable fields for an ExamCentre. centre_code is immutable and rejected if supplied."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=3, max_length=160)
    address: str | None = Field(default=None, min_length=5, max_length=255)
    city: str | None = Field(default=None, min_length=2, max_length=100)
    state: str | None = Field(default=None, min_length=2, max_length=100)
    country: str | None = Field(default=None, min_length=2, max_length=100)
    postal_code: str | None = Field(default=None, min_length=3, max_length=20)
    contact_person: str | None = Field(default=None, min_length=2, max_length=120)
    contact_email: str | None = Field(default=None, min_length=5, max_length=254)
    contact_phone: str | None = Field(default=None, min_length=6, max_length=32)

    @field_validator("name")
    @classmethod
    def _val_name(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(value, field_label="name", min_len=3, max_len=160)
            if value is not None
            else None
        )

    @field_validator("address")
    @classmethod
    def _val_address(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(
                value, field_label="address", min_len=5, max_len=255
            )
            if value is not None
            else None
        )

    @field_validator("city")
    @classmethod
    def _val_city(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(value, field_label="city", min_len=2, max_len=100)
            if value is not None
            else None
        )

    @field_validator("state")
    @classmethod
    def _val_state(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(value, field_label="state", min_len=2, max_len=100)
            if value is not None
            else None
        )

    @field_validator("country")
    @classmethod
    def _val_country(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(
                value, field_label="country", min_len=2, max_len=100
            )
            if value is not None
            else None
        )

    @field_validator("postal_code")
    @classmethod
    def _val_postal(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(CONTROL_CHARS_RE.sub("", value).strip().upper().split())
        if not POSTAL_CODE_RE.fullmatch(cleaned):
            raise ValueError(
                "postal_code must be 3-20 alphanumeric, space, or hyphen characters"
            )
        return cleaned

    @field_validator("contact_person")
    @classmethod
    def _val_person(cls, value: str | None) -> str | None:
        return (
            sanitize_structured_text(
                value, field_label="contact_person", min_len=2, max_len=120
            )
            if value is not None
            else None
        )

    @field_validator("contact_email")
    @classmethod
    def _val_email(cls, value: str | None) -> str | None:
        return validate_contact_email(value) if value is not None else None

    @field_validator("contact_phone")
    @classmethod
    def _val_phone(cls, value: str | None) -> str | None:
        return validate_contact_phone(value) if value is not None else None


class ExamCentreDeactivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_revoke: bool = False
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = CONTROL_CHARS_RE.sub("", value).strip()
        if not stripped:
            return None
        return sanitize_structured_text(
            stripped, field_label="reason", min_len=3, max_len=500
        )


class ExamCentreOut(BaseModel):
    public_id: str
    centre_code: str
    name: str
    address: str
    city: str
    state: str
    country: str
    postal_code: str
    contact_person: str
    contact_email: str
    contact_phone: str
    is_active: bool
    active_assignment_count: int = 0
    created_at: datetime
    updated_at: datetime
    created_by_username: str | None = None
    updated_by_username: str | None = None


class ExamCentreDetailOut(ExamCentreOut):
    assignment_status_counts: dict[str, int] = Field(default_factory=dict)


class PaginatedExamCentresOut(BaseModel):
    items: list[ExamCentreOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class CentreDeviceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_label: str = Field(min_length=2, max_length=120)

    @field_validator("device_label")
    @classmethod
    def _val_label(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="device_label", min_len=2, max_len=120
        )


class CentreDeviceRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _val_revoke_reason(cls, value: str) -> str:
        return sanitize_structured_text(
            value, field_label="reason", min_len=5, max_len=500
        )


class CentreDeviceOut(BaseModel):
    public_id: str
    device_label: str
    token_prefix: str
    is_active: bool
    revoked_at: datetime | None = None
    revoke_reason: str | None = None
    last_seen_at: datetime | None = None
    created_at: datetime


class CentreDeviceEnrolledOut(CentreDeviceOut):
    enrolment_token: str
    one_time_notice: str = (
        "Store this device enrolment token securely on the workstation. It will not be shown again."
    )
