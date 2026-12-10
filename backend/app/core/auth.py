"""Password hashing (Argon2) and JWT token utilities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt import InvalidTokenError as PyJWTInvalidTokenError

from app.core.config import Settings

_password_hasher = PasswordHasher()


class TokenError(Exception):
    """Raised when a JWT is missing, malformed, tampered with, or expired."""


@dataclass(frozen=True)
class TokenPayload:
    user_id: int
    username: str
    role: str
    exp: datetime
    session_id: str | None = None


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def create_access_token(
    *,
    user_id: int,
    username: str,
    role: str,
    settings: Settings,
    session_id: str | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed JWT access token with a 30-minute default expiry."""
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.jwt_expire_minutes))
    payload: dict[str, object] = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    if session_id:
        payload["sid"] = session_id
    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and verify a JWT token, rejecting expired or tampered tokens."""
    if not token:
        raise TokenError("Missing token")
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "exp", "username"]},
        )
        user_id = int(raw["sub"])
        exp = datetime.fromtimestamp(int(raw["exp"]), tz=timezone.utc)
        raw_sid = raw.get("sid")
        return TokenPayload(
            user_id=user_id,
            username=str(raw["username"]),
            role=str(raw["role"]),
            exp=exp,
            session_id=str(raw_sid) if raw_sid else None,
        )
    except (PyJWTInvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise TokenError("Invalid or expired token") from exc
