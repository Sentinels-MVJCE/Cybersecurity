"""Comprehensive tests for Phase 3A-1: Exam Centres, Exam Sessions, Assignments, Audit, Security, and Migrations."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text

from app.core.db import get_session_factory
from app.models import (
    AssignmentStatus,
    AssignmentStatusHistory,
    AuditLog,
    CentreExamAssignment,
    ExamCentre,
    ExamSession,
    GenerationConfig,
    Job,
    JobStatus,
    Paper,
    PaperBatch,
    Topic,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import audit
from app.services import batch_job_service
from app.schemas.batch import GenerationConfigCreateRequest
from tests.conftest import BACKEND_DIR, login_client


def _valid_centre_payload(code: str = "CTR-BLR-01", **overrides) -> dict:
    base = {
        "centre_code": code,
        "name": "Bengaluru Central Campus",
        "address": "12 MG Road, Ashok Nagar",
        "city": "Bengaluru",
        "state": "Karnataka",
        "country": "India",
        "postal_code": "560001",
        "contact_person": "Dr. Meera Nair",
        "contact_email": f"{code.lower()}@centre.example",
        "contact_phone": "+918040001234",
    }
    base.update(overrides)
    return base


def _create_success_batch(db_session, admin_user: User, seed: int = 101) -> tuple[PaperBatch, list[Paper]]:
    topics = list(db_session.scalars(select(Topic).order_by(Topic.id.asc())).all())
    cfg = batch_job_service.create_generation_config(
        db_session,
        payload=GenerationConfigCreateRequest(
            name=f"Phase3A1 Batch Config {seed}",
            num_papers=3,
            questions_per_paper=4,
            topic_quotas={topics[0].id: 2, topics[1].id: 2},
            max_per_setter=3,
            difficulty_map={"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            fairness_target_spread=1.0,
        ),
        actor=admin_user,
    )
    job, batch, _reused = batch_job_service.enqueue_batch_generation(
        db_session,
        config_public_id=cfg.public_id,
        seed=seed,
        actor=admin_user,
        run_sync=True,
    )
    assert job is not None and job.status == JobStatus.SUCCESS
    assert batch is not None
    papers = list(
        db_session.scalars(
            select(Paper)
            .where(Paper.batch_id == batch.id)
            .order_by(Paper.paper_index.asc())
        ).all()
    )
    return batch, papers


def _assert_no_internal_ids_or_answers(obj: object) -> None:
    forbidden_keys = {
        "id",
        "centre_id",
        "paper_id",
        "batch_id",
        "exam_session_id",
        "created_by",
        "updated_by",
        "revoked_by",
        "correct_option",
        "questions",
        "ciphertext_b64",
        "wrapped_dek_b64",
        "encrypted_payload_b64",
        "encrypted_wrapped_dek_b64",
    }
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in forbidden_keys, f"Forbidden internal/sensitive key exposed: {k}"
            _assert_no_internal_ids_or_answers(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_internal_ids_or_answers(item)


def test_centres_crud_validation_duplicates_search_and_immutability(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])

    # Invalid inputs -> 422 field-level errors
    bad_email = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload("CTR-BAD1", contact_email="not-an-email"),
    )
    assert bad_email.status_code == 422
    assert any("contact_email" in str(e.get("loc")) for e in bad_email.json()["detail"])

    bad_phone = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload("CTR-BAD2", contact_phone="12345"),
    )
    assert bad_phone.status_code == 422
    assert any("contact_phone" in str(e.get("loc")) for e in bad_phone.json()["detail"])

    bad_xss = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload("CTR-BAD3", name="<script>alert(1)</script>"),
    )
    assert bad_xss.status_code == 422

    # Valid create normalizes centre_code uppercase & E.164 phone
    created = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload(
            "  ctr-hyd-01 ",
            contact_email="HYD@Centre.Example",
            contact_phone="+91 40 2345 6789",
            city="Hyderabad",
            state="Telangana",
        ),
    )
    assert created.status_code == 201, created.text
    c_data = created.json()
    _assert_no_internal_ids_or_answers(c_data)
    assert c_data["centre_code"] == "CTR-HYD-01"
    assert c_data["contact_email"] == "hyd@centre.example"
    assert c_data["contact_phone"] == "+914023456789"
    assert c_data["is_active"] is True
    c_pub = c_data["public_id"]

    # Duplicate code (different casing & whitespace) -> 409
    dup = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload("CTR-HYD-01"),
    )
    assert dup.status_code == 409

    # Updating centre_code is rejected (immutable)
    imm = client.patch(
        f"/api/admin/centres/{c_pub}",
        json={"centre_code": "CTR-MUTATED", "name": "New Name"},
    )
    assert imm.status_code == 422

    # Edit valid fields
    upd = client.patch(
        f"/api/admin/centres/{c_pub}",
        json={
            "name": "Hyderabad Cyber Campus",
            "contact_email": "updated-hyd@centre.example",
            "contact_phone": "+914023456700",
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["name"] == "Hyderabad Cyber Campus"
    assert upd.json()["centre_code"] == "CTR-HYD-01"

    # Search, filter by state, sort, and pagination
    search_res = client.get("/api/admin/centres?search=hyderabad&state=Telangana")
    assert search_res.status_code == 200
    assert search_res.json()["total"] == 1
    assert search_res.json()["items"][0]["centre_code"] == "CTR-HYD-01"

    # Deactivate & reactivate without assignments
    deact = client.post(f"/api/admin/centres/{c_pub}/deactivate", json={})
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    react = client.post(f"/api/admin/centres/{c_pub}/activate")
    assert react.status_code == 200
    assert react.json()["is_active"] is True

    # Unknown public ID -> 404
    assert client.get("/api/admin/centres/00000000-0000-0000-0000-000000000000").status_code == 404


def test_concurrent_duplicate_centre_code_caught_by_db_constraint(
    seeded_db, test_env
) -> None:
    from app.services import centre_service
    from app.schemas.centres import ExamCentreCreateRequest
    from app.services.exceptions import DuplicateResourceError

    factory = get_session_factory()
    admin_id = seeded_db.scalar(select(User.id).where(User.username == "admin"))
    results: list[str] = []
    barrier = threading.Barrier(2)

    def worker(idx: int) -> None:
        with factory() as s:
            actor = s.get(User, admin_id)
            assert actor is not None
            payload = ExamCentreCreateRequest(**_valid_centre_payload("CTR-RACE-01"))
            barrier.wait()
            try:
                centre_service.create_centre(s, payload=payload, actor=actor)
                results.append("CREATED")
            except DuplicateResourceError:
                results.append("DUPLICATE")

    t1 = threading.Thread(target=worker, args=(1,))
    t2 = threading.Thread(target=worker, args=(2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(results) == ["CREATED", "DUPLICATE"]


def test_assignments_multi_paper_atomic_validation_dst_and_lifecycle(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    batch, papers = _create_success_batch(seeded_db, admin, seed=202)
    batch2, papers2 = _create_success_batch(seeded_db, admin, seed=203)

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])

    # Eligible batches & papers endpoints
    elig_b = client.get("/api/admin/assignments/eligible-batches")
    assert elig_b.status_code == 200
    assert any(b["public_id"] == batch.public_id for b in elig_b.json())

    elig_p = client.get(f"/api/admin/assignments/eligible-batches/{batch.public_id}/papers")
    assert elig_p.status_code == 200
    assert len(elig_p.json()) == 3
    _assert_no_internal_ids_or_answers(elig_p.json())

    # Create two active centres and one inactive centre
    c1 = client.post("/api/admin/centres", json=_valid_centre_payload("CTR-A1")).json()
    c2 = client.post("/api/admin/centres", json=_valid_centre_payload("CTR-A2")).json()
    c_inactive = client.post("/api/admin/centres", json=_valid_centre_payload("CTR-OFF")).json()
    assert client.post(f"/api/admin/centres/{c_inactive['public_id']}/deactivate", json={}).status_code == 200

    # --- Schedule Validation & DST Checks ---
    # 1. Invalid IANA timezone -> 422
    bad_tz = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Bad TZ Session",
            "exam_date": "2027-06-01",
            "start_utc": "2027-06-01T09:00:00Z",
            "end_utc": "2027-06-01T10:30:00Z",
            "timezone": "IST",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert bad_tz.status_code == 422

    # 2. Past start time -> 422
    past = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Past Session",
            "exam_date": "2020-01-10",
            "start_utc": "2020-01-10T09:00:00Z",
            "end_utc": "2020-01-10T10:30:00Z",
            "timezone": "UTC",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert past.status_code == 422

    # 3. DST spring-forward edge case (America/New_York 2027-03-14 01:30 EST -> 03:30 EDT is 60 elapsed min, NOT 120!)
    bad_dst = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "DST Mismatch",
            "exam_date": "2027-03-14",
            "start_utc": "2027-03-14T06:30:00Z",
            "end_utc": "2027-03-14T07:30:00Z",
            "timezone": "America/New_York",
            "duration_minutes": 120,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert bad_dst.status_code == 422

    # 4. UTC date vs local timezone date mismatch (22:00Z is next day in Asia/Kolkata)
    bad_date = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "TZ Date Mismatch",
            "exam_date": "2027-05-10",
            "start_utc": "2027-05-10T22:00:00Z",
            "end_utc": "2027-05-10T23:30:00Z",
            "timezone": "Asia/Kolkata",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert bad_date.status_code == 422

    # 5. Inactive centre rejected (409)
    inact_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Inactive Centre Attempt",
            "exam_date": "2027-06-15",
            "start_utc": "2027-06-15T09:00:00Z",
            "end_utc": "2027-06-15T10:30:00Z",
            "timezone": "UTC",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c_inactive["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert inact_resp.status_code == 409

    # 6. Non-SUCCESS batch rejected (409)
    failed_job = Job(
        public_id=new_uuid(),
        type="BATCH_PAPER_GENERATION",
        status=JobStatus.FAILED,
        progress_done=0,
        progress_total=1,
        created_by=admin.id,
        created_at=utc_now(),
    )
    seeded_db.add(failed_job)
    seeded_db.flush()
    failed_batch = PaperBatch(
        public_id=new_uuid(),
        job_id=failed_job.id,
        config_id=batch.config_id,
        config_snapshot_json=batch.config_snapshot_json,
        snapshot_hash=batch.snapshot_hash,
        seed=9999,
        algorithm_version=batch.algorithm_version,
        idempotency_key="f" * 64,
        num_papers=1,
        questions_per_paper=4,
        fairness_report_json="{}",
        overlap_report_json="{}",
        distribution_summary_json="{}",
        duration_ms=10,
        created_by=admin.id,
        created_at=utc_now(),
    )
    seeded_db.add(failed_batch)
    seeded_db.commit()

    bad_batch_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Failed Batch Attempt",
            "exam_date": "2027-06-15",
            "start_utc": "2027-06-15T09:00:00Z",
            "end_utc": "2027-06-15T10:30:00Z",
            "timezone": "UTC",
            "duration_minutes": 90,
            "batch_public_id": failed_batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert bad_batch_resp.status_code == 409

    # 7. Atomic rollback on one bad paper (papers[0] is valid in batch, papers2[0] is from batch2!)
    sessions_before = seeded_db.execute(text("SELECT COUNT(*) FROM exam_sessions")).scalar_one()
    assigns_before = seeded_db.execute(text("SELECT COUNT(*) FROM centre_exam_assignments")).scalar_one()
    mixed_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Atomic Rollback Session",
            "exam_date": "2027-06-15",
            "start_utc": "2027-06-15T09:00:00Z",
            "end_utc": "2027-06-15T10:30:00Z",
            "timezone": "UTC",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id, papers2[0].public_id],
        },
    )
    assert mixed_resp.status_code == 422
    assert any(
        err.get("paper_public_id") == papers2[0].public_id
        for err in mixed_resp.json()["detail"]
    )
    assert seeded_db.execute(text("SELECT COUNT(*) FROM exam_sessions")).scalar_one() == sessions_before
    assert seeded_db.execute(text("SELECT COUNT(*) FROM centre_exam_assignments")).scalar_one() == assigns_before

    # 8. Valid DST-safe multi-paper create (2 papers for c1 in America/New_York spring-forward, 60 min)
    valid_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "National Cyber Entrance DST Shift",
            "exam_date": "2027-03-14",
            "start_utc": "2027-03-14T06:30:00Z",
            "end_utc": "2027-03-14T07:30:00Z",
            "timezone": "America/New_York",
            "duration_minutes": 60,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id, papers[1].public_id],
            "release_policy": {"early_unlock_minutes": 15, "require_dual_custody": True, "notes": "DST verified"},
        },
    )
    assert valid_resp.status_code == 201, valid_resp.text
    created_data = valid_resp.json()
    _assert_no_internal_ids_or_answers(created_data)
    session_pub = created_data["session"]["public_id"]
    assert len(created_data["assignments"]) == 2
    a0 = created_data["assignments"][0]
    a1 = created_data["assignments"][1]
    assert a0["status"] == "DRAFT"
    assert a0["paper_content_hash_snapshot"] == papers[0].paper_content_hash
    assert a0["manifest_hash_snapshot"] == papers[0].manifest_content_hash
    assert len(a0["history"]) == 1
    assert a0["history"][0]["to_status"] == "DRAFT"

    # 9. Duplicate active assignment for same (session, paper, centre) rejected (409)
    dup_assign = client.post(
        f"/api/admin/exam-sessions/{session_pub}/assignments",
        json={
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert dup_assign.status_code == 409

    # Same paper CAN be assigned to a DIFFERENT active centre (c2) in the same session
    diff_centre_assign = client.post(
        f"/api/admin/exam-sessions/{session_pub}/assignments",
        json={
            "batch_public_id": batch.public_id,
            "centre_public_id": c2["public_id"],
            "paper_public_ids": [papers[0].public_id],
        },
    )
    assert diff_centre_assign.status_code == 201

    # 10. Edit allowed in DRAFT
    edit_draft = client.patch(
        f"/api/admin/assignments/{a0['public_id']}",
        json={
            "release_policy": {"early_unlock_minutes": 20, "require_dual_custody": True, "notes": "Updated draft policy"},
            "session": {"title": "National Cyber Entrance Updated"},
        },
    )
    assert edit_draft.status_code == 200
    assert edit_draft.json()["release_policy"]["early_unlock_minutes"] == 20
    assert edit_draft.json()["exam_session"]["title"] == "National Cyber Entrance Updated"

    # 11. State machine enforcement
    # Invalid: DRAFT -> ACTIVE, DRAFT -> COMPLETED
    assert client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "ACTIVE"},
    ).status_code == 409
    assert client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "COMPLETED"},
    ).status_code == 409

    # Valid: DRAFT -> SCHEDULED
    sched = client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "SCHEDULED", "reason": "Confirmed by board"},
    )
    assert sched.status_code == 200
    assert sched.json()["status"] == "SCHEDULED"

    # Invalid: SCHEDULED -> COMPLETED
    assert client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "COMPLETED"},
    ).status_code == 409

    # Valid: edit still allowed in SCHEDULED
    assert client.patch(
        f"/api/admin/assignments/{a0['public_id']}",
        json={"release_policy": {"early_unlock_minutes": 25, "require_dual_custody": True}},
    ).status_code == 200

    # Valid: SCHEDULED -> ACTIVE
    act = client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "ACTIVE"},
    )
    assert act.status_code == 200
    assert act.json()["status"] == "ACTIVE"

    # Edit BLOCKED in ACTIVE
    assert client.patch(
        f"/api/admin/assignments/{a0['public_id']}",
        json={"release_policy": {"early_unlock_minutes": 10, "require_dual_custody": True}},
    ).status_code == 409

    # Revoke without reason -> 422
    assert client.post(
        f"/api/admin/assignments/{a0['public_id']}/revoke",
        json={"reason": "no"},
    ).status_code == 422

    # Valid: ACTIVE -> COMPLETED on a0
    comp = client.post(
        f"/api/admin/assignments/{a0['public_id']}/transition",
        json={"target_status": "COMPLETED"},
    )
    assert comp.status_code == 200
    assert comp.json()["status"] == "COMPLETED"

    # Terminal COMPLETED blocks all transitions and edits
    assert client.post(
        f"/api/admin/assignments/{a0['public_id']}/revoke",
        json={"reason": "Attempt revoke after complete"},
    ).status_code == 409
    assert client.patch(
        f"/api/admin/assignments/{a0['public_id']}",
        json={"clear_release_policy": True},
    ).status_code == 409

    # Revoke a1 (in DRAFT) with valid reason, then verify duplicate re-assignment IS allowed after REVOKE
    rev = client.post(
        f"/api/admin/assignments/{a1['public_id']}/revoke",
        json={"reason": "Replacing paper prior to sealing"},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "REVOKED"
    assert rev.json()["revoke_reason"] == "Replacing paper prior to sealing"

    reassign_after_revoke = client.post(
        f"/api/admin/exam-sessions/{session_pub}/assignments",
        json={
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [papers[1].public_id],
        },
    )
    assert reassign_after_revoke.status_code == 201

    # Cancel test on newly created assignment (a_cancel -> CANCELLED)
    new_a_pub = reassign_after_revoke.json()["assignments"][-1]["public_id"]
    canc = client.post(
        f"/api/admin/assignments/{new_a_pub}/cancel",
        json={"reason": "Shift merged"},
    )
    assert canc.status_code == 200
    assert canc.json()["status"] == "CANCELLED"
    assert canc.json()["history"][-1]["to_status"] == "CANCELLED"

    # Verify centre deactivation with live assignment:
    # c2 still has papers[0] in DRAFT -> deactivate blocked without confirm_revoke, then succeeds with confirm_revoke=true
    blocked_deact = client.post(
        f"/api/admin/centres/{c2['public_id']}/deactivate",
        json={"confirm_revoke": False},
    )
    assert blocked_deact.status_code == 409
    assert "DRAFT: 1" in blocked_deact.json()["detail"]

    confirmed_deact = client.post(
        f"/api/admin/centres/{c2['public_id']}/deactivate",
        json={"confirm_revoke": True, "reason": "Centre network outage"},
    )
    assert confirmed_deact.status_code == 200
    assert confirmed_deact.json()["is_active"] is False
    assert confirmed_deact.json()["active_assignment_count"] == 0
    assert confirmed_deact.json()["assignment_status_counts"]["REVOKED"] == 1


def test_phase3a1_rbac_audit_pii_protection_and_rollback(
    client, seeded_db, monkeypatch, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    batch, papers = _create_success_batch(seeded_db, admin, seed=303)

    # Anonymous access blocked (401)
    assert client.get("/api/admin/centres").status_code == 401
    assert client.get("/api/admin/assignments").status_code == 401
    assert client.get("/api/admin/assignments/eligible-batches").status_code == 401
    assert client.get("/api/admin/exam-sessions").status_code == 401

    # Setter access blocked (403)
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    for method, path, body in [
        ("GET", "/api/admin/centres", None),
        ("POST", "/api/admin/centres", _valid_centre_payload("CTR-BLK")),
        ("GET", "/api/admin/centres/fake-id", None),
        ("PATCH", "/api/admin/centres/fake-id", {"name": "Blocked"}),
        ("POST", "/api/admin/centres/fake-id/activate", None),
        ("POST", "/api/admin/centres/fake-id/deactivate", {}),
        ("GET", "/api/admin/assignments/eligible-batches", None),
        ("GET", f"/api/admin/assignments/eligible-batches/{batch.public_id}/papers", None),
        ("GET", "/api/admin/assignments", None),
        ("GET", "/api/admin/exam-sessions", None),
        ("POST", "/api/admin/exam-sessions", {}),
    ]:
        if method == "GET":
            res = client.get(path)
        elif method == "PATCH":
            res = client.patch(path, json=body)
        else:
            res = client.post(path, json=body)
        assert res.status_code == 403, f"Expected 403 for {method} {path}, got {res.status_code}"

    # Admin creates centre and edits PII fields
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_email = "pii-private@example.org"
    secret_phone = "+919876501234"
    secret_person = "Private Coordinator Name"
    c = client.post(
        "/api/admin/centres",
        json=_valid_centre_payload(
            "CTR-AUDIT",
            contact_email=secret_email,
            contact_phone=secret_phone,
            contact_person=secret_person,
        ),
    ).json()

    client.patch(
        f"/api/admin/centres/{c['public_id']}",
        json={
            "city": "Chennai",
            "contact_email": "new-private@example.org",
            "contact_phone": "+919876509999",
        },
    )

    # Verify audit chain is valid and NO PII values appear anywhere in audit_logs
    chain = audit.verify_audit_chain(seeded_db)
    assert chain.valid is True
    all_logs = list(seeded_db.scalars(select(AuditLog)).all())
    for log in all_logs:
        assert secret_email not in log.details_json
        assert secret_phone not in log.details_json
        assert secret_person not in log.details_json
        assert "new-private@example.org" not in log.details_json
        assert "+919876509999" not in log.details_json

    upd_log = next(l for l in all_logs if l.event_type == "CENTRE_UPDATED")
    upd_details = json.loads(upd_log.details_json)
    assert "contact_email" in upd_details["changed_fields"]
    assert "city" in upd_details["changed_fields"]
    assert "city" in upd_details["changes"]
    assert "contact_email" not in upd_details["changes"]

    # Audit write failure must roll back the centre creation
    def failing_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit log failure")

    monkeypatch.setattr("app.services.centre_service.record_audit_event", failing_audit)
    with pytest.raises(RuntimeError, match="Simulated audit log failure"):
        from app.schemas.centres import ExamCentreCreateRequest
        from app.services import centre_service

        centre_service.create_centre(
            seeded_db,
            payload=ExamCentreCreateRequest(**_valid_centre_payload("CTR-ROLLBACK")),
            actor=admin,
        )
    seeded_db.rollback()
    assert (
        seeded_db.scalar(
            select(ExamCentre.id).where(ExamCentre.centre_code == "CTR-ROLLBACK")
        )
        is None
    )


def test_phase3a1_migration_up_down_on_phase2_copy_with_existing_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "phase2_copy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to Phase 2 head (0003) and populate Phase 1-2 rows including exam_centres + paper_distributions
    command.upgrade(alembic_cfg, "0003_phase2_batch_engine")
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, username, password_hash, role, is_active, created_at) "
                "VALUES (1, 'admin', 'h', 'ADMIN', 1, '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO exam_centres (id, code, name, location, is_active, created_at) "
                "VALUES (10, 'CTR-LEGACY', 'Legacy Exam Centre', 'Kochi', 1, '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO papers (id, public_id, created_by, created_at, random_seed, manifest_json, fingerprint_sha256, is_encrypted) "
                "VALUES (20, 'paper-uuid-20', 1, '2026-12-01 00:00:00', 42, '{}', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO paper_distributions (id, distribution_uid, paper_id, centre_id, status, "
                "ephemeral_pub_b64, wrapped_dek_b64, wrap_nonce_b64, ciphertext_b64, payload_nonce_b64, "
                "watermark_sha256, created_by, created_at) "
                "VALUES (30, 'dist-uid-30', 20, 10, 'SEALED', 'pub', 'dek', 'wn', 'ct', 'pn', 'wm', 1, '2026-12-01 00:00:00')"
            )
        )

    # Upgrade 0003 -> 0004
    command.upgrade(alembic_cfg, "head")
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, public_id, centre_code, name, city, is_active "
                "FROM exam_centres WHERE id = 10"
            )
        ).fetchone()
        assert row is not None
        assert row.centre_code == "CTR-LEGACY"
        assert row.city == "Kochi"
        assert len(row.public_id) == 36
        dist = conn.execute(
            text("SELECT centre_id FROM paper_distributions WHERE id = 30")
        ).fetchone()
        assert dist is not None and dist.centre_id == 10

    # Downgrade 0004 -> 0003 and verify Phase 2 data remains intact
    command.downgrade(alembic_cfg, "0003_phase2_batch_engine")
    with engine.connect() as conn:
        row_down = conn.execute(
            text("SELECT id, code, name, location FROM exam_centres WHERE id = 10")
        ).fetchone()
        assert row_down is not None
        assert row_down.code == "CTR-LEGACY"
        assert row_down.location == "Kochi"

    # Re-upgrade to head cleanly
    command.upgrade(alembic_cfg, "head")
    engine.dispose()
