"""Domain exceptions raised by the service layer (independent of FastAPI)."""

from __future__ import annotations


class ServiceError(Exception):
    """Base exception for domain errors."""


class NotFoundError(ServiceError):
    """Requested resource does not exist."""


class AuthenticationError(ServiceError):
    """Credentials or second-factor verification failed."""


class ForbiddenError(ServiceError):
    """Caller lacks permission to perform the requested action."""


class DuplicateQuestionError(ServiceError):
    """Question matches an existing entry after normalization."""


class DuplicateResourceError(ServiceError):
    """Resource (topic, username, centre code, etc.) already exists."""


class InvalidStateError(ServiceError):
    """Action is invalid for the entity's current lifecycle state."""


class LockedError(ServiceError):
    """Resource is locked (e.g., exam paper/session placed under leak-response lock)."""


class InsufficientQuestionPoolError(ServiceError):
    """Not enough eligible questions exist to satisfy generation constraints."""


class InvalidGenerationConfigError(ServiceError):
    """Paper generation configuration is invalid or unsatisfiable."""


class FieldValidationError(ServiceError):
    """Domain validation error tied to a specific input field."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


class PaperAssignmentValidationError(ServiceError):
    """Multi-paper assignment error returning per-paper validation details."""

    def __init__(
        self,
        message: str,
        *,
        paper_errors: list[dict[str, object]],
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.paper_errors = paper_errors
        self.status_code = status_code


class RateLimitError(ServiceError):
    """Raised when brute-force protection triggers backoff or lockout."""

    def __init__(self, message: str, *, retry_after_seconds: int = 60) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))
