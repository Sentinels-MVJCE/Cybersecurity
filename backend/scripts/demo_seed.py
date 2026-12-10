"""Repeatable hackathon demonstration seed script with `--reset` support and generated demo credentials.

Never uses hardcoded production secrets; generates ephemeral demo passwords/passcodes/tokens per run
and prints the non-secret demo instructions alongside generated credentials for live walkthroughs.
"""

from __future__ import annotations

import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import secrets
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import SeedSettings, get_settings
from app.core.db import get_engine, get_session_factory, reset_db_globals
from app.models import (
    AssignmentStatus,
    CentreExamAssignment,
    ExamCentre,
    Paper,
    Topic,
    User,
)
from app.models.entities import utc_now
from app.schemas.assignments import ExamSessionCreateRequest
from app.schemas.batch import GenerationConfigCreateRequest
from app.schemas.centres import ExamCentreCreateRequest
from app.services import (
    answer_key_service,
    assignment_service,
    batch_job_service,
    cbt_service,
    centre_service,
    device_service,
    download_service,
    package_service,
    readiness_service,
    release_service,
)
from app.schemas.cbt import CandidateProvisionItem
from scripts.seed import seed_database


def _fresh_demo_password(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(9)}"


def seed_demo_environment(*, reset: bool = False) -> dict[str, object]:
    """Optionally reset the SQLite database to Alembic head and seed a ready-to-demo Phase 1-4 environment."""
    settings = get_settings()
    if reset:
        reset_db_globals()
        if settings.database_url.startswith("sqlite:///"):
            db_file = Path(settings.database_url.replace("sqlite:///", "", 1))
            if not db_file.is_absolute():
                db_file = (BACKEND_DIR / db_file).resolve()
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(db_file) + suffix)
                if p.exists():
                    p.unlink()
        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", settings.database_url)
        command.upgrade(alembic_cfg, "head")
        reset_db_globals()
        get_engine()

    demo_creds = {
        "admin": os.getenv("DEMO_ADMIN_PASSWORD") or _fresh_demo_password("Adm"),
        "admin2": _fresh_demo_password("Adm2"),
        "admin3": _fresh_demo_password("Adm3"),
        "admin4": _fresh_demo_password("Adm4"),
        "admin5": _fresh_demo_password("Adm5"),
        "setter1": os.getenv("DEMO_SETTER_PASSWORD") or _fresh_demo_password("Set1"),
        "setter2": _fresh_demo_password("Set2"),
    }

    with get_session_factory()() as db:
        seed_res = seed_database(
            db,
            SeedSettings(
                admin_username="admin",
                admin_password=demo_creds["admin"],
                setter1_username="setter1",
                setter1_password=demo_creds["setter1"],
                setter2_username="setter2",
                setter2_password=demo_creds["setter2"],
                extra_admins=tuple((f"admin{i}", demo_creds[f"admin{i}"]) for i in range(2, 6)),
            ),
        )
        shares: dict[str, str] = seed_res.get("issued_shares", {})  # type: ignore[assignment]
        admin = db.scalar(select(User).where(User.username == "admin"))
        assert admin is not None

        existing_demo = db.scalar(
            select(ExamCentre).where(ExamCentre.centre_code == "DEMO-CTR-01")
        )
        if existing_demo is not None:
            return {
                "status": "ALREADY_SEEDED",
                "message": "Demo centre DEMO-CTR-01 already exists. Re-run with --reset for clean demo state.",
            }

        topics = list(db.scalars(select(Topic).order_by(Topic.id.asc())).all())
        cfg = batch_job_service.create_generation_config(
            db,
            payload=GenerationConfigCreateRequest(
                name="Hackathon Demo Config",
                num_papers=2,
                questions_per_paper=6,
                topic_quotas={topics[0].id: 3, topics[1].id: 3},
                max_per_setter=4,
                difficulty_map={"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
                fairness_target_spread=1.0,
            ),
            actor=admin,
        )
        _job, batch, _reused = batch_job_service.enqueue_batch_generation(
            db, config_public_id=cfg.public_id, seed=4242, actor=admin, run_sync=True
        )
        assert batch is not None
        paper = db.scalar(
            select(Paper).where(Paper.batch_id == batch.id).order_by(Paper.paper_index.asc())
        )
        assert paper is not None

        centre, _counts = centre_service.create_centre(
            db,
            payload=ExamCentreCreateRequest(
                centre_code="DEMO-CTR-01",
                name="Hackathon Demo LAN Examination Hub",
                address="100 Security Blvd",
                city="Bengaluru",
                state="Karnataka",
                country="India",
                postal_code="560001",
                contact_person="Demo Invigilator",
                contact_email="demo.centre@example.org",
                contact_phone="+918040001234",
            ),
            actor=admin,
        )

        start_dt = utc_now() + timedelta(minutes=10)
        end_dt = start_dt + timedelta(minutes=90)
        session = assignment_service.create_session_with_assignments(
            db,
            payload=ExamSessionCreateRequest(
                title="Hackathon Demo Cybersecurity Examination",
                exam_date=start_dt.date(),
                start_utc=start_dt,
                end_utc=end_dt,
                timezone="UTC",
                duration_minutes=90,
                batch_public_id=batch.public_id,
                centre_public_id=centre.public_id,
                paper_public_ids=[paper.public_id],
                release_policy={"early_unlock_minutes": 30, "require_dual_custody": True},
            ),
            actor=admin,
        )
        assignment = session.assignments[0]
        assignment_service.transition_assignment_status(
            db,
            assignment_public_id=assignment.public_id,
            target_status=AssignmentStatus.SCHEDULED,
            reason="Scheduled by demo_seed",
            actor=admin,
        )

        pkg, _ = package_service.generate_package_for_assignment(
            db, assignment_public_id=assignment.public_id, centre_public_id=centre.public_id, actor=admin
        )
        download_service.start_or_resume_download(
            db, package_public_id=pkg.public_id, centre_public_id=centre.public_id, actor=admin
        )
        db.expire_all()
        readiness_service.verify_package_online(
            db, package_public_id=pkg.public_id, target="centre", centre_public_id=centre.public_id, actor=admin
        )
        readiness = readiness_service.evaluate_assignment_readiness(
            db, assignment_public_id=assignment.public_id, centre_public_id=centre.public_id, actor=admin
        )

        answer_key_service.provision_sealed_answer_key(
            db, assignment_public_id=assignment.public_id, actor=admin
        )
        auth_res = release_service.provision_centre_auth_code(
            db,
            assignment_public_id=assignment.public_id,
            centre_public_id=centre.public_id,
            actor=admin,
        )
        raw_auth_code = auth_res.raw_authorization_code
        device, raw_device_token = device_service.enrol_centre_device(
            db,
            centre_public_id=centre.public_id,
            device_label="DEMO-SEAT-01",
            actor=admin,
        )

        cand1_pin = _fresh_demo_password("Pin1")
        cand2_pin = _fresh_demo_password("Pin2")
        cbt_service.provision_candidates(
            db,
            assignment_public_id=assignment.public_id,
            centre_public_id=centre.public_id,
            items=[
                CandidateProvisionItem(
                    roll_number="DEMO-001",
                    full_name="Asha Demo Candidate",
                    seat_label="A-01",
                    passcode=cand1_pin,
                ),
                CandidateProvisionItem(
                    roll_number="DEMO-002",
                    full_name="Rohan Demo Candidate",
                    seat_label="A-02",
                    passcode=cand2_pin,
                ),
            ],
            actor=admin,
        )

        return {
            "status": "DEMO_READY",
            "users": {
                "admin": demo_creds["admin"],
                "setter1": demo_creds["setter1"],
            },
            "custodian_shares": shares,
            "centre_code": centre.centre_code,
            "centre_public_id": centre.public_id,
            "session_title": session.title,
            "assignment_public_id": assignment.public_id,
            "package_public_id": pkg.public_id,
            "readiness_status": readiness.status.value,
            "centre_authorization_code": raw_auth_code,
            "workstation_device_label": device.device_label,
            "workstation_enrolment_token": raw_device_token,
            "candidates": [
                {"roll_number": "DEMO-001", "passcode": cand1_pin},
                {"roll_number": "DEMO-002", "passcode": cand2_pin},
            ],
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Repeatable hackathon demo seed.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Recreate SQLite database cleanly from Alembic migrations before seeding.",
    )
    args = parser.parse_args()
    summary = seed_demo_environment(reset=args.reset)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
