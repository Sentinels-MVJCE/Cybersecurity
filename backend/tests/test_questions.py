"""Tests for question lifecycle, hidden setter IDs, topic creation, setter management, and duplicate detection."""

from __future__ import annotations

from sqlalchemy import select

from app.models import (
    CreatedVia,
    Difficulty,
    Question,
    QuestionEditHistory,
    QuestionSecurityStatus,
    QuestionStatus,
    QuestionVersionFingerprint,
    Topic,
    User,
)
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


def test_setter_api_hides_internal_ids_and_prevents_ownership_spoofing(client, test_env) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    payload = _sample_payload(topic_id=1, suffix="hidden-ids")
    # Attempt to spoof setter_id, status, and reviewer fields
    payload["setter_id"] = 3
    payload["status"] = "APPROVED"
    payload["reviewed_by"] = 1

    create_resp = client.post("/api/questions", json=payload)
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()

    # Must NOT expose internal DB Question ID or Setter ID
    assert "id" not in created
    assert "setter_id" not in created
    assert "reviewed_by" not in created
    assert "reviewer_username" not in created
    assert created["status"] == "PENDING"
    assert created["public_id"]

    # /mine also must omit internal IDs and belong only to setter1 (10 seeded + 1 new)
    mine_resp = client.get("/api/questions/mine")
    assert mine_resp.status_code == 200
    items = mine_resp.json()["items"]
    assert len(items) == 11
    assert all("id" not in item and "setter_id" not in item for item in items)
    assert any(item["public_id"] == created["public_id"] for item in items)

    # Setter 2 cannot view or edit setter 1's question by public_id (setter2 has 10 seeded)
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    assert client.get("/api/questions/mine").json()["total"] == 10
    assert client.get(f"/api/questions/{created['public_id']}").status_code == 403
    assert (
        client.put(
            f"/api/questions/{created['public_id']}",
            json=_sample_payload(topic_id=1, suffix="hijack"),
        ).status_code
        == 403
    )


def test_setter_can_create_topics_and_duplicates_rejected(client, test_env) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])

    # Empty / too short rejected
    assert client.post("/api/topics", json={"name": "   "}).status_code == 422
    assert client.post("/api/topics", json={"name": "A"}).status_code == 422

    # Case-insensitive duplicate of existing predefined topic rejected
    assert client.post("/api/topics", json={"name": "  network   SECURITY "}).status_code == 409

    # Create a brand new topic
    created_topic = client.post("/api/topics", json={"name": "  Cloud   Container Security "})
    assert created_topic.status_code == 201, created_topic.text
    topic_data = created_topic.json()
    assert topic_data["name"] == "Cloud Container Security"
    assert topic_data["is_active"] is True

    # Immediately available to another setter and usable for question submission
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    topics = client.get("/api/topics").json()
    assert any(t["id"] == topic_data["id"] and t["name"] == "Cloud Container Security" for t in topics)

    q_resp = client.post(
        "/api/questions",
        json=_sample_payload(topic_id=topic_data["id"], suffix="cloud-1"),
    )
    assert q_resp.status_code == 201
    assert q_resp.json()["topic_name"] == "Cloud Container Security"

    # Admin renames and deactivates the topic; existing question retains its association
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    patch_resp = client.patch(
        f"/api/admin/topics/{topic_data['id']}",
        json={"name": "Cloud & Kubernetes Security", "is_active": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "Cloud & Kubernetes Security"
    assert patch_resp.json()["is_active"] is False
    assert patch_resp.json()["question_count"] == 1

    # Setter2 still sees the updated topic name on their existing question
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    mine2 = client.get("/api/questions/mine").json()["items"]
    assert any(item["topic_name"] == "Cloud & Kubernetes Security" for item in mine2)
    # Inactive topic is hidden from active topic dropdown
    active_topics = client.get("/api/topics").json()
    assert all(t["id"] != topic_data["id"] for t in active_topics)


def test_admin_can_create_activate_and_deactivate_setters(client, test_env) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])

    create_resp = client.post(
        "/api/admin/setters",
        json={"username": "setter3", "password": "Setter3StrongPassword!"},
    )
    assert create_resp.status_code == 201
    assert create_resp.json()["username"] == "setter3"
    assert create_resp.json()["is_active"] is True
    assert "id" not in create_resp.json()

    # Duplicate username -> 409
    assert (
        client.post(
            "/api/admin/setters",
            json={"username": "setter3", "password": "Setter3StrongPassword!"},
        ).status_code
        == 409
    )

    # New setter can log in
    login_client(client, "setter3", "Setter3StrongPassword!")
    assert client.get("/api/me").status_code == 200

    # Admin deactivates setter3
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    deact = client.patch("/api/admin/setters/setter3/status", json={"is_active": False})
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    # Deactivated setter cannot log in
    bad_login = client.post(
        "/api/auth/login",
        json={"username": "setter3", "password": "Setter3StrongPassword!"},
    )
    assert bad_login.status_code == 401

    # Reactivating allows login again
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    react = client.patch("/api/admin/setters/setter3/status", json={"is_active": True})
    assert react.status_code == 200
    login_client(client, "setter3", "Setter3StrongPassword!")


def test_setter_submit_edit_and_admin_review_lifecycle(client, test_env) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    create_resp = client.post("/api/questions", json=_sample_payload(topic_id=1, suffix="alpha"))
    assert create_resp.status_code == 201
    public_id = create_resp.json()["public_id"]

    # Admin locates the question in admin queue
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    admin_list = client.get("/api/admin/questions?status=PENDING&setter_username=setter1").json()
    assert admin_list["total"] == 1
    qid = admin_list["items"][0]["id"]
    assert admin_list["items"][0]["setter_username"] == "setter1"
    assert "setter_id" not in admin_list["items"][0]

    # Admin rejects without reason -> 422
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

    # Setter 1 edits REJECTED question via public_id -> returns to PENDING
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    edit_resp = client.put(
        f"/api/questions/{public_id}",
        json=_sample_payload(topic_id=1, suffix="alpha-revised"),
    )
    assert edit_resp.status_code == 200
    edited = edit_resp.json()
    assert edited["status"] == "PENDING"
    assert edited["rejection_reason"] is None

    # Admin approves PENDING question -> immutable
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    approve_resp = client.post(f"/api/admin/questions/{qid}/approve")
    assert approve_resp.status_code == 200
    assert approve_resp.json()["status"] == "APPROVED"
    assert approve_resp.json()["reviewer_username"] == "admin"

    assert client.post(f"/api/admin/questions/{qid}/approve").status_code == 409
    assert client.post(f"/api/admin/questions/{qid}/reject", json={"reason": "Too late"}).status_code == 409

    # Setter cannot edit an APPROVED question
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert (
        client.put(
            f"/api/questions/{public_id}",
            json=_sample_payload(topic_id=1, suffix="gamma"),
        ).status_code
        == 409
    )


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

    bad_text = _sample_payload()
    bad_text["text"] = "Too short"
    r1 = client.post("/api/questions", json=bad_text)
    assert r1.status_code == 422
    assert any("text" in err["loc"] for err in r1.json()["detail"])

    dup_opts = _sample_payload()
    dup_opts["option_a"] = "TLS Handshake"
    dup_opts["option_b"] = "  tls   handshake "
    assert client.post("/api/questions", json=dup_opts).status_code == 422

    bad_enum = _sample_payload()
    bad_enum["correct_option"] = "E"
    bad_enum["difficulty"] = "IMPOSSIBLE"
    assert client.post("/api/questions", json=bad_enum).status_code == 422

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
    assert client.post("/api/questions", json=dup).status_code == 409


def test_admin_question_filters_and_pagination(client, test_env) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    resp = client.get(
        "/api/admin/questions?topic_id=1&setter_username=setter1&status=APPROVED&page=1&page_size=3"
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 5
    assert data["total_pages"] == 2
    assert len(data["items"]) == 3
    assert all(
        q["topic_id"] == 1 and q["setter_username"] == "setter1" and q["status"] == "APPROVED"
        for q in data["items"]
    )


def test_setter3_submission_attribution_fingerprints_and_admin_bank_visibility(
    client, seeded_db, test_env
) -> None:
    # Create setter3 as admin, log in as setter3, create a topic and submit a question
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    s3_create = client.post(
        "/api/admin/setters",
        json={"username": "setter3", "password": "Setter3Strong!99"},
    )
    assert s3_create.status_code == 201, s3_create.text

    login_client(client, "setter3", "Setter3Strong!99")
    t_resp = client.post("/api/topics", json={"name": "Applied Cryptography"})
    assert t_resp.status_code == 201, t_resp.text
    topic_id = t_resp.json()["id"]

    payload = _sample_payload(topic_id=topic_id, suffix="setter3-attr")
    sub = client.post(
        "/api/questions",
        json=payload,
        headers={"X-Client-Fingerprint": "setter3-browser-device-01"},
    )
    assert sub.status_code == 201, sub.text
    sdata = sub.json()
    assert sdata["status"] == "PENDING"
    assert sdata["security_status"] == "ACTIVE"

    seeded_db.expire_all()
    q_row = seeded_db.scalar(select(Question).where(Question.public_id == sdata["public_id"]))
    assert q_row is not None
    assert q_row.author_user_id == q_row.setter_id
    assert q_row.acting_session_id is not None
    assert q_row.source_ip is not None
    assert q_row.device_fingerprint == "setter3-browser-device-01"
    assert q_row.created_via == CreatedVia.SETTER
    assert q_row.security_status == QuestionSecurityStatus.ACTIVE

    hist = seeded_db.scalar(
        select(QuestionEditHistory).where(QuestionEditHistory.question_id == q_row.id)
    )
    assert hist is not None and hist.device_fingerprint == "setter3-browser-device-01"

    fp = seeded_db.scalar(
        select(QuestionVersionFingerprint).where(
            QuestionVersionFingerprint.question_id == q_row.id
        )
    )
    assert fp is not None and fp.version_number == 1

    # Question appears in Admin Question Bank immediately as PENDING
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    bank = client.get(
        "/api/admin/questions?setter_username=setter3&status=PENDING&page=1&page_size=20"
    )
    assert bank.status_code == 200
    items = bank.json()["items"]
    assert any(item["public_id"] == q_row.public_id for item in items)


def test_blocked_duplicate_and_invalid_replaces_question_return_clean_4xx(
    client, seeded_db, test_env
) -> None:
    active_q = seeded_db.scalar(
        select(Question).where(
            Question.status == QuestionStatus.APPROVED,
            Question.security_status == QuestionSecurityStatus.ACTIVE,
        )
    )
    assert active_q is not None

    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    # Referencing a non-leaked ACTIVE question in replaces_question_public_id -> clean 422
    bad_rep = _sample_payload(topic_id=active_q.topic_id, suffix="bad-replace-ref")
    bad_rep["replaces_question_public_id"] = active_q.public_id
    r_bad = client.post("/api/questions", json=bad_rep)
    assert r_bad.status_code == 422
    assert "replaces_question_public_id" in str(r_bad.json()["detail"])

    # Blocked question duplicate screening -> clean 409 Conflict (never 500)
    active_q.security_status = QuestionSecurityStatus.QUARANTINED
    seeded_db.commit()
    dup_blocked = {
        "topic_id": active_q.topic_id,
        "difficulty": active_q.difficulty.value,
        "text": active_q.text,
        "option_a": active_q.option_a,
        "option_b": active_q.option_b,
        "option_c": active_q.option_c,
        "option_d": active_q.option_d,
        "correct_option": active_q.correct_option,
    }
    r_blk = client.post("/api/questions", json=dup_blocked)
    assert r_blk.status_code == 409
    assert "duplicate" in r_blk.json()["detail"].lower()
