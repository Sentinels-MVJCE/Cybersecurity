"""Tests for question lifecycle, validation, RBAC isolation, and duplicate detection."""

from __future__ import annotations

from sqlalchemy import select

from app.models import Difficulty, Question, QuestionStatus, Topic, User
from app.models.entities import utc_now
from app.services.question_service import compute_question_normalized_hash
from tests.conftest import login_client


def _sample_payload(topic_id: int = 1, suffix: str = "unique-1") -> dict:
    return {
        "topic_id": topic_id,
        "difficulty": "MEDIUM",
        "text": f"Which security control enforces least privilege for service {suffix}?",
        "option_a": f"Role Based Access Control {suffix}",
        "option_b": "Shared Root Credential",
        "option_c": "Disable Firewall Rules",
        "option_d": "Plaintext Config Storage",
        "correct_option": "A",
    }


def test_setter_submit_isolation_edit_and_admin_review_lifecycle(client, test_env) -> None:
    # Setter 1 submits a question (even attempting to inject status=APPROVED)
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    payload = _sample_payload(topic_id=1, suffix="alpha")
    payload["status"] = "APPROVED"
    payload["reviewed_by"] = 1
    create_resp = client.post("/api/questions", json=payload)
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    qid = created["id"]
    assert created["status"] == "PENDING"
    assert created["reviewed_by"] is None
    assert created["reviewed_at"] is None
    assert created["setter_username"] == "setter1"

    # Setter 1 sees it in /mine
    mine_resp = client.get("/api/questions/mine")
    assert mine_resp.status_code == 200
    assert any(item["id"] == qid for item in mine_resp.json()["items"])

    # Setter 2 cannot see or edit Setter 1's question
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    mine2_resp = client.get("/api/questions/mine")
    assert all(item["id"] != qid for item in mine2_resp.json()["items"])
    assert client.get(f"/api/questions/{qid}").status_code == 403
    assert client.put(f"/api/questions/{qid}", json=_sample_payload(topic_id=1, suffix="beta")).status_code == 403

    # Admin rejects without reason -> 422
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.post(f"/api/admin/questions/{qid}/reject", json={"reason": "  "}).status_code == 422

    # Admin rejects with reason -> records reviewer & timestamp
    reject_resp = client.post(
        f"/api/admin/questions/{qid}/reject",
        json={"reason": "Clarify scope of service accounts"},
    )
    assert reject_resp.status_code == 200
    rejected = reject_resp.json()
    assert rejected["status"] == "REJECTED"
    assert rejected["reviewer_username"] == "admin"
    assert rejected["reviewed_at"] is not None
    assert rejected["rejection_reason"] == "Clarify scope of service accounts"

    # Setter 1 edits REJECTED question -> returns to PENDING
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    updated_payload = _sample_payload(topic_id=1, suffix="alpha-revised")
    edit_resp = client.put(f"/api/questions/{qid}", json=updated_payload)
    assert edit_resp.status_code == 200
    edited = edit_resp.json()
    assert edited["status"] == "PENDING"
    assert edited["reviewed_by"] is None
    assert edited["reviewed_at"] is None
    assert edited["rejection_reason"] is None

    # Admin approves PENDING question -> immutable
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    approve_resp = client.post(f"/api/admin/questions/{qid}/approve")
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["status"] == "APPROVED"
    assert approved["reviewer_username"] == "admin"
    assert approved["reviewed_at"] is not None

    # Cannot approve or reject an already APPROVED question
    assert client.post(f"/api/admin/questions/{qid}/approve").status_code == 409
    assert client.post(f"/api/admin/questions/{qid}/reject", json={"reason": "Too late"}).status_code == 409

    # Setter cannot edit an APPROVED question
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.put(f"/api/questions/{qid}", json=_sample_payload(topic_id=1, suffix="gamma")).status_code == 409


def test_admin_cannot_approve_self_authored_question(client, seeded_db, test_env) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert admin is not None and topic is not None

    text = "Admin authored question that must not be self-approved in review?"
    q = Question(
        setter_id=admin.id,
        topic_id=topic.id,
        difficulty=Difficulty.EASY,
        text=text,
        option_a="Option One",
        option_b="Option Two",
        option_c="Option Three",
        option_d="Option Four",
        correct_option="A",
        status=QuestionStatus.PENDING,
        normalized_hash=compute_question_normalized_hash(
            text=text,
            option_a="Option One",
            option_b="Option Two",
            option_c="Option Three",
            option_d="Option Four",
        ),
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    seeded_db.add(q)
    seeded_db.commit()

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    resp = client.post(f"/api/admin/questions/{q.id}/approve")
    assert resp.status_code == 403


def test_question_validation_errors_422(client, test_env) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])

    # Short text
    bad_text = _sample_payload()
    bad_text["text"] = "Too short"
    r1 = client.post("/api/questions", json=bad_text)
    assert r1.status_code == 422
    assert any("text" in err["loc"] for err in r1.json()["detail"])

    # Non-distinct options (case/spacing difference)
    dup_opts = _sample_payload()
    dup_opts["option_a"] = "TLS Handshake"
    dup_opts["option_b"] = "  tls   handshake "
    r2 = client.post("/api/questions", json=dup_opts)
    assert r2.status_code == 422

    # Invalid correct_option & difficulty
    bad_enum = _sample_payload()
    bad_enum["correct_option"] = "E"
    bad_enum["difficulty"] = "IMPOSSIBLE"
    r3 = client.post("/api/questions", json=bad_enum)
    assert r3.status_code == 422

    # Non-existent topic_id
    bad_topic = _sample_payload(topic_id=99999)
    r4 = client.post("/api/questions", json=bad_topic)
    assert r4.status_code == 422
    assert any("topic_id" in err["loc"] for err in r4.json()["detail"])


def test_duplicate_detection_returns_409_across_casing_spacing_punctuation_and_option_order(
    client, test_env
) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    first = {
        "topic_id": 1,
        "difficulty": "EASY",
        "text": "What is the primary purpose of Mutual TLS (mTLS)?",
        "option_a": "Authenticate both client and server!",
        "option_b": "Compress HTTP headers",
        "option_c": "Replace DNS resolution",
        "option_d": "Disable certificate validation",
        "correct_option": "A",
    }
    assert client.post("/api/questions", json=first).status_code == 201

    # Different setter, altered casing/spacing/punctuation AND swapped options
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    dup = {
        "topic_id": 2,
        "difficulty": "HARD",
        "text": "  what   is the primary purpose of mutual tls mtls  ?? ",
        "option_a": "disable certificate validation",
        "option_b": "Replace DNS resolution...",
        "option_c": "authenticate   both client and server",
        "option_d": "COMPRESS HTTP HEADERS",
        "correct_option": "C",
    }
    dup_resp = client.post("/api/questions", json=dup)
    assert dup_resp.status_code == 409


def test_admin_question_filters_and_pagination(client, test_env) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    resp = client.get("/api/admin/questions?topic_id=1&status=APPROVED&page=1&page_size=4")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 10
    assert data["total_pages"] == 3
    assert len(data["items"]) == 4
    assert all(q["topic_id"] == 1 and q["status"] == "APPROVED" for q in data["items"])
