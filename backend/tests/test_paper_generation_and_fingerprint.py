"""Tests for paper generation reproducibility, pool enforcement, and SHA-256 fingerprinting."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.models import Difficulty, Paper, PaperQuestion, Question, QuestionStatus, User
from app.models.entities import utc_now
from app.services import fingerprint_service, paper_generation_service
from app.services.question_service import compute_question_normalized_hash
from tests.conftest import login_client


def test_pure_services_do_not_import_fastapi() -> None:
    import ast
    import inspect

    for module in (fingerprint_service, paper_generation_service):
        tree = ast.parse(inspect.getsource(module))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module.split(".")[0])
        assert "fastapi" not in imported
        assert "starlette" not in imported


def test_seed_is_idempotent_and_balanced(seeded_db, test_env) -> None:
    from app.core.config import SeedSettings
    from scripts.seed import seed_database

    seed_settings = SeedSettings(
        admin_username=test_env["SEED_ADMIN_USERNAME"],
        admin_password=test_env["SEED_ADMIN_PASSWORD"],
        setter1_username=test_env["SEED_SETTER1_USERNAME"],
        setter1_password=test_env["SEED_SETTER1_PASSWORD"],
        setter2_username=test_env["SEED_SETTER2_USERNAME"],
        setter2_password=test_env["SEED_SETTER2_PASSWORD"],
    )
    second_run = seed_database(seeded_db, seed_settings)
    assert second_run["questions_created"] == 0

    questions = seeded_db.scalars(select(Question)).all()
    assert len(questions) == 20
    assert all(q.status == QuestionStatus.APPROVED for q in questions)
    assert len([q for q in questions if q.topic_id == 1]) == 10
    assert len([q for q in questions if q.topic_id == 2]) == 10
    assert len({q.difficulty for q in questions}) == 3


def test_paper_generation_reproducibility_and_approved_only(client, seeded_db, test_env) -> None:
    setter1 = seeded_db.scalar(select(User).where(User.username == "setter1"))
    assert setter1 is not None
    # Add PENDING and REJECTED questions to confirm they are never selected
    for idx, st in enumerate((QuestionStatus.PENDING, QuestionStatus.REJECTED), start=1):
        txt = f"Non-approved question number {idx} should never be selected?"
        q = Question(
            setter_id=setter1.id,
            topic_id=1,
            difficulty=Difficulty.EASY,
            text=txt,
            option_a="A1",
            option_b="B1",
            option_c="C1",
            option_d="D1",
            correct_option="A",
            status=st,
            normalized_hash=compute_question_normalized_hash(
                text=txt, option_a="A1", option_b="B1", option_c="C1", option_d="D1"
            ),
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        seeded_db.add(q)
    seeded_db.commit()

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    p1 = client.post("/api/admin/papers/generate", json={"seed": 1337})
    p2 = client.post("/api/admin/papers/generate", json={"seed": 1337})
    p3 = client.post("/api/admin/papers/generate", json={"seed": 9001})

    assert p1.status_code == 201, p1.text
    assert p2.status_code == 201, p2.text
    assert p3.status_code == 201, p3.text

    d1, d2, d3 = p1.json(), p2.json(), p3.json()
    ids1 = [item["question"]["id"] for item in d1["questions"]]
    ids2 = [item["question"]["id"] for item in d2["questions"]]
    ids3 = [item["question"]["id"] for item in d3["questions"]]

    assert len(ids1) == 10
    assert ids1 == ids2
    assert ids1 != ids3
    assert all(item["question"]["status"] == "APPROVED" for item in d1["questions"])
    assert sum(1 for item in d1["questions"] if item["question"]["topic_id"] == 1) == 5
    assert sum(1 for item in d1["questions"] if item["question"]["topic_id"] == 2) == 5


def test_insufficient_pool_returns_clear_4xx(client, seeded_db, test_env) -> None:
    # Demote enough questions in topic 1 to PENDING so < 5 APPROVED remain
    topic1_questions = seeded_db.scalars(
        select(Question).where(Question.topic_id == 1)
    ).all()
    for q in topic1_questions[:6]:
        q.status = QuestionStatus.PENDING
    seeded_db.commit()

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    resp = client.post("/api/admin/papers/generate", json={"seed": 7})
    assert 400 <= resp.status_code < 500
    assert "Insufficient APPROVED questions" in resp.json()["detail"]


def test_canonical_manifest_and_hash_sensitivity() -> None:
    ts = datetime(2026, 12, 10, 12, 0, 5, tzinfo=timezone.utc)
    fp1 = fingerprint_service.create_paper_fingerprint(
        paper_id=1, generated_at=ts, question_ids=[3, 1, 2]
    )
    fp2 = fingerprint_service.create_paper_fingerprint(
        paper_id=1, generated_at=ts, question_ids=[3, 1, 2]
    )
    assert fp1 == fp2
    assert fp1.manifest_json == '{"generated_at_utc":"2026-12-10T12:00:05Z","paper_id":1,"question_ids":[3,1,2]}'

    # Changing order, ID, or timestamp changes the hash
    fp_order = fingerprint_service.create_paper_fingerprint(
        paper_id=1, generated_at=ts, question_ids=[1, 3, 2]
    )
    fp_id = fingerprint_service.create_paper_fingerprint(
        paper_id=1, generated_at=ts, question_ids=[3, 1, 99]
    )
    fp_ts = fingerprint_service.create_paper_fingerprint(
        paper_id=1,
        generated_at=datetime(2026, 12, 10, 12, 0, 6, tzinfo=timezone.utc),
        question_ids=[3, 1, 2],
    )
    assert len({fp1.fingerprint_sha256, fp_order.fingerprint_sha256, fp_id.fingerprint_sha256, fp_ts.fingerprint_sha256}) == 4


def test_verify_endpoint_detects_untampered_and_db_tampering(client, seeded_db, test_env) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    gen_resp = client.post("/api/admin/papers/generate", json={"seed": 42})
    assert gen_resp.status_code == 201
    paper_id = gen_resp.json()["id"]

    # Untampered paper verifies true
    ok_resp = client.post(f"/api/admin/papers/{paper_id}/verify")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["valid"] is True
    assert ok_resp.json()["manifest_matches_rows"] is True

    # Direct DB modification 1: swap two positions in paper_questions
    seeded_db.execute(
        text(
            "UPDATE paper_questions SET position = 99 WHERE paper_id = :pid AND position = 1"
        ),
        {"pid": paper_id},
    )
    seeded_db.commit()
    seeded_db.expire_all()

    tampered_row_resp = client.post(f"/api/admin/papers/{paper_id}/verify")
    assert tampered_row_resp.status_code == 200
    assert tampered_row_resp.json()["valid"] is False
    assert tampered_row_resp.json()["manifest_matches_rows"] is False

    # Restore position, then tamper directly with manifest_json
    seeded_db.execute(
        text(
            "UPDATE paper_questions SET position = 1 WHERE paper_id = :pid AND position = 99"
        ),
        {"pid": paper_id},
    )
    paper = seeded_db.get(Paper, paper_id)
    assert paper is not None
    parsed = json.loads(paper.manifest_json)
    parsed["question_ids"][0] = 9999
    seeded_db.execute(
        text("UPDATE papers SET manifest_json = :m WHERE id = :pid"),
        {"m": json.dumps(parsed, sort_keys=True, separators=(",", ":")), "pid": paper_id},
    )
    seeded_db.commit()
    seeded_db.expire_all()

    tampered_manifest_resp = client.post(f"/api/admin/papers/{paper_id}/verify")
    assert tampered_manifest_resp.status_code == 200
    assert tampered_manifest_resp.json()["valid"] is False
