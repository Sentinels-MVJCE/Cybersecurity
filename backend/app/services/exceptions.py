"""Domain exceptions raised by the service layer (independent of FastAPI)."""

from __future__ import annotations


class ServiceError(Exception):
    """Base exception for domain errors."""


class NotFoundError(ServiceError):
    """Requested resource does not exist."""


class ForbiddenError(ServiceError):
    """Caller lacks permission to perform the requested action."""


class DuplicateQuestionError(ServiceError):
    """Question matches an existing entry after normalization."""


class DuplicateResourceError(ServiceError):
    """Resource (topic, username, centre code, etc.) already exists."""


class InvalidStateError(ServiceError):
    """Action is invalid for the entity's current lifecycle state."""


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
