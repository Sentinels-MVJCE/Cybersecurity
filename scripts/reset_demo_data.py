#!/usr/bin/env python3
"""Development-only demo database reset script.

Refuses to run unless BOTH:
1. Environment variable `APP_ENV=development`
2. CLI flag `--i-understand`

Never exposed via any HTTP API route or UI action. Copies the active SQLite
database to a timestamped backup outside the repository before recreating the
schema via Alembic migrations and standard seed (`backend/scripts/seed.py`).
Leaves `.env` and `.custodian_shares.json` completely untouched.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"


def _resolve_sqlite_db_path(database_url: str) -> Path:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise RuntimeError(
            f"Refusing reset: only local SQLite databases are supported (got {database_url!r})."
        )
    raw_path = database_url[len(prefix) :]
    if raw_path == ":memory:" or not raw_path:
        raise RuntimeError("Refusing reset: in-memory SQLite database cannot be reset on disk.")
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = (BACKEND_DIR / candidate).resolve()
    else:
        candidate = candidate.resolve()
    return candidate


def _ensure_outside_repo(target: Path) -> Path:
    resolved = target.resolve()
    try:
        resolved.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return resolved
    raise RuntimeError(
        f"Refusing backup path {resolved}: backups must stay outside the repository ({REPO_ROOT})."
    )


def _backup_sqlite_database(db_path: Path, backup_dir: Path) -> Path | None:
    if not db_path.exists():
        return None
    safe_dir = _ensure_outside_repo(backup_dir)
    safe_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = safe_dir / f"{db_path.stem}.backup.{stamp}{db_path.suffix}"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(backup_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return backup_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Development-only demo database reset (backs up DB outside repo first)."
    )
    parser.add_argument(
        "--i-understand",
        action="store_true",
        help="Required acknowledgement confirming you understand local DB data will be replaced.",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Optional backup directory outside the repository (defaults to system temp).",
    )
    return parser.parse_args(argv)


def run_reset(
    argv: list[str] | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> int:
    env = environ if environ is not None else os.environ
    args = parse_args(argv)

    print("=== ExamShield Development-Only Demo Reset ===")
    print("This operation removes local database records including:")
    print("  - security alerts, audit logs, and alert acknowledgements")
    print("  - leak reports, active/resolved locks, and investigation cases")
    print("  - generated papers, batches, assignments, packages, and CBT attempts")
    print("  - admin TOTP enrollments, recovery codes, edit tokens, and user sessions")
    print(
        "WARNING: TOTP enrollment, active sessions, and edit tokens WILL be cleared. "
        "Any Admin must re-enroll TOTP before performing step-up operations afterwards."
    )
    print("Preserved untouched: .env and .custodian_shares.json")

    app_env = str(env.get("APP_ENV", "")).strip()
    if app_env != "development":
        print(
            f"REFUSED: APP_ENV must equal 'development' (got {app_env!r}). No files were modified.",
            file=sys.stderr,
        )
        return 2

    if not args.i_understand:
        print(
            "REFUSED: missing required --i-understand flag. No files were modified.",
            file=sys.stderr,
        )
        return 2

    env_file = REPO_ROOT / ".env"
    if env_file.is_file() and environ is None:
        load_dotenv(dotenv_path=env_file, override=False)

    database_url = env.get("DATABASE_URL") or os.getenv("DATABASE_URL") or "sqlite:///./exam_system.db"
    db_path = _resolve_sqlite_db_path(database_url)
    resolved_database_url = f"sqlite:///{db_path.as_posix()}"
    backup_dir = args.backup_dir or (Path(tempfile.gettempdir()) / "examshield-demo-backups")
    backup_path = _backup_sqlite_database(db_path, backup_dir)
    if backup_path is not None:
        print(f"Database backed up outside repository to: {backup_path}")
    else:
        print(f"No existing database at {db_path}; creating fresh demo database.")

    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    # Ensure config & engine point to the resolved absolute DATABASE_URL regardless of CWD
    old_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = resolved_database_url
    try:
        from app.core.config import get_seed_settings, get_settings
        from app.core.db import get_engine, get_session_factory, reset_db_globals
        from scripts.seed import seed_database

        get_settings.cache_clear()
        reset_db_globals()

        alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", resolved_database_url)
        alembic_command.upgrade(alembic_cfg, "head")

        seed_settings = get_seed_settings()
        with get_session_factory()() as db:
            # Never overwrite .custodian_shares.json or .env on disk
            summary = seed_database(
                db,
                seed_settings,
                custodian_shares_output_path=None,
            )

        print(
            "Reset complete: "
            f"topics={summary['topics']}, users={summary['users']}, "
            f"questions_created={summary['questions_created']}. "
            "Admin must re-enroll TOTP before step-up edits or unlocks."
        )
        return 0
    finally:
        if old_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_db_url


if __name__ == "__main__":
    raise SystemExit(run_reset())
