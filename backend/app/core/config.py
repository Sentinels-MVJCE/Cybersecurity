"""Application configuration loaded strictly from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


def _load_env_file() -> None:
    """Load .env from repository root or backend directory if present."""
    if os.getenv("SKIP_DOTENV", "").lower() in {"1", "true", "yes"}:
        return
    repo_root_env = Path(__file__).resolve().parents[3] / ".env"
    backend_env = Path(__file__).resolve().parents[2] / ".env"
    for candidate in (repo_root_env, backend_env):
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate, override=False)
            break


def _require_env(name: str, min_length: int = 1) -> str:
    value = os.getenv(name)
    if value is None or not value.strip():
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Configure it in the environment or .env file."
        )
    cleaned = value.strip()
    if len(cleaned) < min_length:
        raise RuntimeError(
            f"Environment variable {name} must be at least {min_length} characters long."
        )
    return cleaned


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret_key: str
    jwt_algorithm: str
    jwt_expire_minutes: int
    cookie_name: str
    cookie_secure: bool
    cookie_samesite: str
    cors_origins: tuple[str, ...]
    package_central_dir: str
    package_centre_dir: str
    package_chunk_size_bytes: int
    package_max_bytes: int
    package_readiness_max_age_seconds: int


@dataclass(frozen=True)
class SigningSettings:
    key_id: str
    private_key_b64: str


@dataclass(frozen=True)
class SeedSettings:
    admin_username: str
    admin_password: str
    setter1_username: str
    setter1_password: str
    setter2_username: str
    setter2_password: str
    extra_admins: tuple[tuple[str, str], ...] = field(default_factory=tuple)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and validate runtime settings. Fails fast if secrets are missing."""
    _load_env_file()
    jwt_secret_key = _require_env("JWT_SECRET_KEY", min_length=16)
    database_url = os.getenv("DATABASE_URL", "sqlite:///./exam_system.db").strip()
    jwt_algorithm = os.getenv("JWT_ALGORITHM", "HS256").strip()
    jwt_expire_minutes = int(os.getenv("JWT_EXPIRE_MINUTES", "30"))
    cookie_name = os.getenv("COOKIE_NAME", "access_token").strip()
    cookie_secure = _parse_bool(os.getenv("COOKIE_SECURE"), default=False)
    cookie_samesite = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
    if cookie_samesite not in {"lax", "strict", "none"}:
        raise RuntimeError("COOKIE_SAMESITE must be one of: lax, strict, none")

    raw_origins = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    cors_origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

    backend_root = Path(__file__).resolve().parents[2]
    package_central_dir = os.getenv(
        "PACKAGE_CENTRAL_DIR", str(backend_root / "storage" / "central")
    ).strip()
    package_centre_dir = os.getenv(
        "PACKAGE_CENTRE_DIR", str(backend_root / "storage" / "centres")
    ).strip()
    package_chunk_size_bytes = int(os.getenv("PACKAGE_CHUNK_SIZE_BYTES", "65536"))
    package_max_bytes = int(os.getenv("PACKAGE_MAX_BYTES", str(50 * 1024 * 1024)))
    package_readiness_max_age_seconds = int(
        os.getenv("PACKAGE_READINESS_MAX_AGE_SECONDS", "86400")
    )
    if package_chunk_size_bytes < 1024:
        raise RuntimeError("PACKAGE_CHUNK_SIZE_BYTES must be >= 1024")
    if package_max_bytes < package_chunk_size_bytes:
        raise RuntimeError("PACKAGE_MAX_BYTES must be >= PACKAGE_CHUNK_SIZE_BYTES")

    return Settings(
        database_url=database_url,
        jwt_secret_key=jwt_secret_key,
        jwt_algorithm=jwt_algorithm,
        jwt_expire_minutes=jwt_expire_minutes,
        cookie_name=cookie_name,
        cookie_secure=cookie_secure,
        cookie_samesite=cookie_samesite,
        cors_origins=cors_origins,
        package_central_dir=package_central_dir,
        package_centre_dir=package_centre_dir,
        package_chunk_size_bytes=package_chunk_size_bytes,
        package_max_bytes=package_max_bytes,
        package_readiness_max_age_seconds=package_readiness_max_age_seconds,
    )


def get_signing_settings() -> SigningSettings:
    """Load Ed25519 manifest signing credentials strictly from environment variables."""
    _load_env_file()
    key_id = _require_env("PACKAGE_SIGNING_KEY_ID", min_length=4)
    private_key_b64 = _require_env("PACKAGE_SIGNING_PRIVATE_KEY_B64", min_length=16)
    return SigningSettings(key_id=key_id, private_key_b64=private_key_b64)


def get_seed_settings() -> SeedSettings:
    """Load and validate seed credentials. Fails fast if any password is missing."""
    _load_env_file()
    admin_password = _require_env("SEED_ADMIN_PASSWORD", min_length=6)
    setter1_password = _require_env("SEED_SETTER1_PASSWORD", min_length=6)
    setter2_password = _require_env("SEED_SETTER2_PASSWORD", min_length=6)
    extra_admins = tuple(
        (
            os.getenv(f"SEED_ADMIN{i}_USERNAME", f"admin{i}").strip() or f"admin{i}",
            _require_env(f"SEED_ADMIN{i}_PASSWORD", min_length=6),
        )
        for i in range(2, 6)
    )
    return SeedSettings(
        admin_username=os.getenv("SEED_ADMIN_USERNAME", "admin").strip() or "admin",
        admin_password=admin_password,
        setter1_username=os.getenv("SEED_SETTER1_USERNAME", "setter1").strip() or "setter1",
        setter1_password=setter1_password,
        setter2_username=os.getenv("SEED_SETTER2_USERNAME", "setter2").strip() or "setter2",
        setter2_password=setter2_password,
        extra_admins=extra_admins,
    )
