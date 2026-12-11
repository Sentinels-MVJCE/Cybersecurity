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
    app_deployment_mode: str = "CENTRAL_ONLINE"
    centre_auth_hmac_key: str = ""
    centre_auth_code_ttl_seconds: int = 86400
    auth_max_attempts: int = 5
    auth_lockout_seconds: int = 300
    auth_backoff_base_seconds: int = 2
    release_share_session_ttl_seconds: int = 900
    release_handle_ttl_seconds: int = 14400
    release_clock_drift_seconds: int = 30
    offline_allow_unchecked_revocation: bool = True
    require_separate_release_initiator: bool = False
    candidate_cookie_name: str = "candidate_session"
    candidate_session_ttl_seconds: int = 14400
    candidate_auth_max_attempts: int = 5
    candidate_auth_lockout_seconds: int = 300
    candidate_auth_backoff_base_seconds: int = 0
    backup_storage_dir: str = ""
    sync_export_dir: str = ""
    backup_save_interval: int = 5
    lan_strict_origin_check: bool = False
    require_device_enrolment: bool = False
    device_cookie_name: str = "cbt_device_token"
    restrict_admin_during_exam: bool = False
    admin_allowed_hosts: tuple[str, ...] = ("127.0.0.1", "::1", "localhost", "testclient")
    ssl_certfile: str = ""
    ssl_keyfile: str = ""
    candidate_share_enabled: bool = False
    leak_report_max_per_window: int = 5
    leak_report_window_seconds: int = 300
    stepup_token_ttl_seconds: int = 600
    stepup_max_attempts: int = 5
    stepup_lockout_seconds: int = 300
    paper_question_cap: int = 90
    trust_proxy_headers: bool = False
    anomaly_baseline_sessions: int = 3
    anomaly_setter_lookback_days: int = 7
    anomaly_burst_max_additions: int = 5
    anomaly_burst_window_seconds: int = 600
    leak_near_match_threshold: float = 0.65
    evidence_storage_dir: str = ""
    evidence_max_bytes: int = 10 * 1024 * 1024
    investigation_max_per_window: int = 20
    investigation_window_seconds: int = 300
    suspected_policy: str = "EXCLUDE"
    leak_setter_scope: str = "SETTER_IN_AFFECTED_PAPERS"
    violation_scan_interval_seconds: int = 300


VALID_LEAK_SETTER_SCOPES: tuple[str, ...] = (
    "PAPER_ONLY",
    "SETTER_IN_AFFECTED_PAPERS",
    "SETTER_ALL_QUESTIONS",
)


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

    app_deployment_mode = (
        os.getenv("APP_DEPLOYMENT_MODE", "CENTRAL_ONLINE").strip().upper()
    )
    if app_deployment_mode not in {"CENTRAL_ONLINE", "OFFLINE_CENTRE"}:
        raise RuntimeError(
            "APP_DEPLOYMENT_MODE must be CENTRAL_ONLINE or OFFLINE_CENTRE"
        )
    centre_auth_hmac_key = os.getenv("CENTRE_AUTH_HMAC_KEY", "").strip()
    centre_auth_code_ttl_seconds = int(
        os.getenv("CENTRE_AUTH_CODE_TTL_SECONDS", "86400")
    )
    auth_max_attempts = int(os.getenv("AUTH_MAX_ATTEMPTS", "5"))
    auth_lockout_seconds = int(os.getenv("AUTH_LOCKOUT_SECONDS", "300"))
    auth_backoff_base_seconds = int(os.getenv("AUTH_BACKOFF_BASE_SECONDS", "2"))
    release_share_session_ttl_seconds = int(
        os.getenv("RELEASE_SHARE_SESSION_TTL_SECONDS", "900")
    )
    release_handle_ttl_seconds = int(
        os.getenv("RELEASE_HANDLE_TTL_SECONDS", "14400")
    )
    release_clock_drift_seconds = int(
        os.getenv("RELEASE_CLOCK_DRIFT_SECONDS", "30")
    )
    offline_allow_unchecked_revocation = _parse_bool(
        os.getenv("OFFLINE_ALLOW_UNCHECKED_REVOCATION"), default=True
    )
    require_separate_release_initiator = _parse_bool(
        os.getenv("REQUIRE_SEPARATE_RELEASE_INITIATOR"), default=False
    )
    candidate_cookie_name = os.getenv("CANDIDATE_COOKIE_NAME", "candidate_session").strip()
    candidate_session_ttl_seconds = int(
        os.getenv("CANDIDATE_SESSION_TTL_SECONDS", "14400")
    )
    candidate_auth_max_attempts = int(os.getenv("CANDIDATE_AUTH_MAX_ATTEMPTS", "5"))
    candidate_auth_lockout_seconds = int(
        os.getenv("CANDIDATE_AUTH_LOCKOUT_SECONDS", "300")
    )
    candidate_auth_backoff_base_seconds = int(
        os.getenv("CANDIDATE_AUTH_BACKOFF_BASE_SECONDS", "0")
    )
    backup_storage_dir = os.getenv(
        "BACKUP_STORAGE_DIR", str(backend_root / "storage" / "backups")
    ).strip()
    sync_export_dir = os.getenv(
        "SYNC_EXPORT_DIR", str(backend_root / "storage" / "sync")
    ).strip()
    backup_save_interval = max(1, int(os.getenv("BACKUP_SAVE_INTERVAL", "5")))
    lan_strict_origin_check = _parse_bool(
        os.getenv("LAN_STRICT_ORIGIN_CHECK"), default=False
    )
    require_device_enrolment = _parse_bool(
        os.getenv("REQUIRE_DEVICE_ENROLMENT"), default=False
    )
    device_cookie_name = os.getenv("DEVICE_COOKIE_NAME", "cbt_device_token").strip()
    restrict_admin_during_exam = _parse_bool(
        os.getenv("RESTRICT_ADMIN_DURING_EXAM"), default=False
    )
    raw_admin_hosts = os.getenv(
        "ADMIN_ALLOWED_HOSTS", "127.0.0.1,::1,localhost,testclient"
    )
    admin_allowed_hosts = tuple(
        h.strip() for h in raw_admin_hosts.split(",") if h.strip()
    )
    ssl_certfile = os.getenv("SSL_CERTFILE", "").strip()
    ssl_keyfile = os.getenv("SSL_KEYFILE", "").strip()
    candidate_share_enabled = _parse_bool(
        os.getenv("CANDIDATE_SHARE_ENABLED"), default=False
    )
    leak_report_max_per_window = max(
        1, int(os.getenv("LEAK_REPORT_MAX_PER_WINDOW", "5"))
    )
    leak_report_window_seconds = max(
        10, int(os.getenv("LEAK_REPORT_WINDOW_SECONDS", "300"))
    )
    stepup_token_ttl_seconds = max(
        30, int(os.getenv("STEPUP_TOKEN_TTL_SECONDS", "600"))
    )
    stepup_max_attempts = max(1, int(os.getenv("STEPUP_MAX_ATTEMPTS", "5")))
    stepup_lockout_seconds = max(10, int(os.getenv("STEPUP_LOCKOUT_SECONDS", "300")))
    paper_question_cap = max(1, int(os.getenv("PAPER_QUESTION_CAP", "90")))
    trust_proxy_headers = _parse_bool(os.getenv("TRUST_PROXY_HEADERS"), default=False)
    anomaly_baseline_sessions = max(
        0, int(os.getenv("ANOMALY_BASELINE_SESSIONS", "3"))
    )
    anomaly_setter_lookback_days = max(
        1, int(os.getenv("ANOMALY_SETTER_LOOKBACK_DAYS", "7"))
    )
    anomaly_burst_max_additions = max(
        1, int(os.getenv("ANOMALY_BURST_MAX_ADDITIONS", "5"))
    )
    anomaly_burst_window_seconds = max(
        10, int(os.getenv("ANOMALY_BURST_WINDOW_SECONDS", "600"))
    )
    leak_near_match_threshold = float(os.getenv("LEAK_NEAR_MATCH_THRESHOLD", "0.65"))
    if not (0.0 < leak_near_match_threshold <= 1.0):
        raise RuntimeError("LEAK_NEAR_MATCH_THRESHOLD must be in (0.0, 1.0]")
    evidence_storage_dir = os.getenv(
        "EVIDENCE_STORAGE_DIR", str(backend_root / "storage" / "evidence")
    ).strip()
    evidence_max_bytes = max(
        1024, int(os.getenv("EVIDENCE_MAX_BYTES", str(10 * 1024 * 1024)))
    )
    investigation_max_per_window = max(
        1, int(os.getenv("INVESTIGATION_MAX_PER_WINDOW", "20"))
    )
    investigation_window_seconds = max(
        10, int(os.getenv("INVESTIGATION_WINDOW_SECONDS", "300"))
    )
    suspected_policy = os.getenv("SUSPECTED_POLICY", "EXCLUDE").strip().upper()
    if suspected_policy not in {"EXCLUDE", "ALLOW"}:
        raise RuntimeError("SUSPECTED_POLICY must be EXCLUDE or ALLOW")
    leak_setter_scope = os.getenv("LEAK_SETTER_SCOPE", "SETTER_IN_AFFECTED_PAPERS").strip().upper()
    if leak_setter_scope not in VALID_LEAK_SETTER_SCOPES:
        raise RuntimeError(
            "LEAK_SETTER_SCOPE must be one of PAPER_ONLY, SETTER_IN_AFFECTED_PAPERS, SETTER_ALL_QUESTIONS"
        )
    violation_scan_interval_seconds = max(
        0, int(os.getenv("VIOLATION_SCAN_INTERVAL_SECONDS", "300"))
    )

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
        app_deployment_mode=app_deployment_mode,
        centre_auth_hmac_key=centre_auth_hmac_key,
        centre_auth_code_ttl_seconds=centre_auth_code_ttl_seconds,
        auth_max_attempts=auth_max_attempts,
        auth_lockout_seconds=auth_lockout_seconds,
        auth_backoff_base_seconds=auth_backoff_base_seconds,
        release_share_session_ttl_seconds=release_share_session_ttl_seconds,
        release_handle_ttl_seconds=release_handle_ttl_seconds,
        release_clock_drift_seconds=release_clock_drift_seconds,
        offline_allow_unchecked_revocation=offline_allow_unchecked_revocation,
        require_separate_release_initiator=require_separate_release_initiator,
        candidate_cookie_name=candidate_cookie_name,
        candidate_session_ttl_seconds=candidate_session_ttl_seconds,
        candidate_auth_max_attempts=candidate_auth_max_attempts,
        candidate_auth_lockout_seconds=candidate_auth_lockout_seconds,
        candidate_auth_backoff_base_seconds=candidate_auth_backoff_base_seconds,
        backup_storage_dir=backup_storage_dir,
        sync_export_dir=sync_export_dir,
        backup_save_interval=backup_save_interval,
        lan_strict_origin_check=lan_strict_origin_check,
        require_device_enrolment=require_device_enrolment,
        device_cookie_name=device_cookie_name,
        restrict_admin_during_exam=restrict_admin_during_exam,
        admin_allowed_hosts=admin_allowed_hosts,
        ssl_certfile=ssl_certfile,
        ssl_keyfile=ssl_keyfile,
        candidate_share_enabled=candidate_share_enabled,
        leak_report_max_per_window=leak_report_max_per_window,
        leak_report_window_seconds=leak_report_window_seconds,
        stepup_token_ttl_seconds=stepup_token_ttl_seconds,
        stepup_max_attempts=stepup_max_attempts,
        stepup_lockout_seconds=stepup_lockout_seconds,
        paper_question_cap=paper_question_cap,
        trust_proxy_headers=trust_proxy_headers,
        anomaly_baseline_sessions=anomaly_baseline_sessions,
        anomaly_setter_lookback_days=anomaly_setter_lookback_days,
        anomaly_burst_max_additions=anomaly_burst_max_additions,
        anomaly_burst_window_seconds=anomaly_burst_window_seconds,
        leak_near_match_threshold=leak_near_match_threshold,
        evidence_storage_dir=evidence_storage_dir,
        evidence_max_bytes=evidence_max_bytes,
        investigation_max_per_window=investigation_max_per_window,
        investigation_window_seconds=investigation_window_seconds,
        suspected_policy=suspected_policy,
        leak_setter_scope=leak_setter_scope,
        violation_scan_interval_seconds=violation_scan_interval_seconds,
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
