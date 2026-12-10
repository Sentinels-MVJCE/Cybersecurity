"""Pytest fixtures providing isolated SQLite databases via Alembic migrations."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import SeedSettings, get_settings
from app.core.db import get_session_factory, reset_db_globals
from app.security.signing import generate_ed25519_keypair
from app.services.release_memory import wipe_all_in_memory_release_state
from scripts.seed import seed_database


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    db_path = tmp_path / "test_exam.db"
    env_vars = {
        "SKIP_DOTENV": "1",
        "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        "JWT_SECRET_KEY": "test-only-jwt-secret-key-at-least-32-bytes",
        "JWT_ALGORITHM": "HS256",
        "JWT_EXPIRE_MINUTES": "30",
        "COOKIE_NAME": "access_token",
        "COOKIE_SECURE": "false",
        "COOKIE_SAMESITE": "lax",
        "SEED_ADMIN_USERNAME": "admin",
        "SEED_ADMIN_PASSWORD": "test-admin-password",
        "SEED_ADMIN2_USERNAME": "admin2",
        "SEED_ADMIN2_PASSWORD": "test-admin2-password",
        "SEED_ADMIN3_USERNAME": "admin3",
        "SEED_ADMIN3_PASSWORD": "test-admin3-password",
        "SEED_ADMIN4_USERNAME": "admin4",
        "SEED_ADMIN4_PASSWORD": "test-admin4-password",
        "SEED_ADMIN5_USERNAME": "admin5",
        "SEED_ADMIN5_PASSWORD": "test-admin5-password",
        "SEED_SETTER1_USERNAME": "setter1",
        "SEED_SETTER1_PASSWORD": "test-setter1-password",
        "SEED_SETTER2_USERNAME": "setter2",
        "SEED_SETTER2_PASSWORD": "test-setter2-password",
        "PACKAGE_CENTRAL_DIR": str((tmp_path / "central_packages").resolve()),
        "PACKAGE_CENTRE_DIR": str((tmp_path / "centre_packages").resolve()),
        "PACKAGE_CHUNK_SIZE_BYTES": "4096",
        "PACKAGE_MAX_BYTES": str(10 * 1024 * 1024),
        "PACKAGE_READINESS_MAX_AGE_SECONDS": "86400",
        "PACKAGE_SIGNING_KEY_ID": "test-ed25519-key-v1",
        "PACKAGE_SIGNING_PRIVATE_KEY_B64": generate_ed25519_keypair()[0],
        "APP_DEPLOYMENT_MODE": "CENTRAL_ONLINE",
        "CENTRE_AUTH_HMAC_KEY": "test-centre-auth-hmac-secret-key-32bytes",
        "CENTRE_AUTH_CODE_TTL_SECONDS": "86400",
        "AUTH_MAX_ATTEMPTS": "4",
        "AUTH_LOCKOUT_SECONDS": "300",
        "AUTH_BACKOFF_BASE_SECONDS": "0",
        "RELEASE_SHARE_SESSION_TTL_SECONDS": "900",
        "RELEASE_HANDLE_TTL_SECONDS": "3600",
        "RELEASE_CLOCK_DRIFT_SECONDS": "30",
        "OFFLINE_ALLOW_UNCHECKED_REVOCATION": "true",
        "REQUIRE_SEPARATE_RELEASE_INITIATOR": "false",
        "CANDIDATE_COOKIE_NAME": "candidate_session",
        "CANDIDATE_SESSION_TTL_SECONDS": "14400",
        "CANDIDATE_AUTH_MAX_ATTEMPTS": "4",
        "CANDIDATE_AUTH_LOCKOUT_SECONDS": "300",
        "CANDIDATE_AUTH_BACKOFF_BASE_SECONDS": "0",
        "BACKUP_STORAGE_DIR": str((tmp_path / "backups").resolve()),
        "SYNC_EXPORT_DIR": str((tmp_path / "sync_bundles").resolve()),
        "EVIDENCE_STORAGE_DIR": str((tmp_path / "evidence_vault").resolve()),
        "SUSPECTED_POLICY": "EXCLUDE",
        "BACKUP_SAVE_INTERVAL": "2",
        "LAN_STRICT_ORIGIN_CHECK": "false",
    }
    for key, val in env_vars.items():
        monkeypatch.setenv(key, val)

    get_settings.cache_clear()
    reset_db_globals()

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", env_vars["DATABASE_URL"])
    command.upgrade(alembic_cfg, "head")

    yield env_vars

    wipe_all_in_memory_release_state()
    reset_db_globals()
    get_settings.cache_clear()


@pytest.fixture()
def db_session(test_env: dict[str, str]):
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def seed_result(db_session, test_env: dict[str, str]) -> dict[str, object]:
    seed_settings = SeedSettings(
        admin_username=test_env["SEED_ADMIN_USERNAME"],
        admin_password=test_env["SEED_ADMIN_PASSWORD"],
        setter1_username=test_env["SEED_SETTER1_USERNAME"],
        setter1_password=test_env["SEED_SETTER1_PASSWORD"],
        setter2_username=test_env["SEED_SETTER2_USERNAME"],
        setter2_password=test_env["SEED_SETTER2_PASSWORD"],
        extra_admins=tuple(
            (test_env[f"SEED_ADMIN{i}_USERNAME"], test_env[f"SEED_ADMIN{i}_PASSWORD"])
            for i in range(2, 6)
        ),
    )
    return seed_database(db_session, seed_settings)


@pytest.fixture()
def seeded_db(db_session, seed_result):
    return db_session


@pytest.fixture()
def issued_shares(seed_result: dict[str, object]) -> dict[str, str]:
    return dict(seed_result["issued_shares"])  # type: ignore[arg-type]


@pytest.fixture()
def client(seeded_db):
    from app.main import create_app

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


def login_client(client: TestClient, username: str, password: str) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
