"""Tests for environment fail-fast config, JWT cookies, hidden user IDs, and RBAC."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.auth import create_access_token
from app.core.config import get_seed_settings, get_settings
from app.models import UserRole
from tests.conftest import login_client


def test_missing_jwt_secret_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        get_settings()
    get_settings.cache_clear()


def test_missing_seed_password_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.delenv("SEED_ADMIN_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="SEED_ADMIN_PASSWORD"):
        get_seed_settings()


def test_no_separate_trustee_role_remains() -> None:
    assert sorted(role.value for role in UserRole) == ["ADMIN", "SETTER"]


def test_login_sets_httponly_cookie_and_hides_internal_ids(client, test_env) -> None:
    # Admin login & /api/me must NOT expose Admin ID or passwords
    resp = client.post(
        "/api/auth/login",
        json={
            "username": test_env["SEED_ADMIN_USERNAME"],
            "password": test_env["SEED_ADMIN_PASSWORD"],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["username"] == "admin"
    assert body["role"] == "ADMIN"
    assert "id" not in body
    assert "password" not in body
    assert "password_hash" not in body

    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "access_token=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    me_resp = client.get("/api/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "admin"
    assert "id" not in me_resp.json()

    # Setter login & /api/me must NOT expose Setter ID
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    setter_me = client.get("/api/me").json()
    assert setter_me["role"] == "SETTER"
    assert "id" not in setter_me


def test_unauthenticated_and_logout_flow(client, test_env) -> None:
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/topics").status_code == 401
    assert client.get("/api/questions/mine").status_code == 401
    assert client.get("/api/admin/questions").status_code == 401

    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/me").status_code == 200

    logout_resp = client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    assert client.get("/api/me").status_code == 401


def test_expired_and_tampered_tokens_rejected(client) -> None:
    settings = get_settings()

    expired = create_access_token(
        user_id=1,
        username="admin",
        role="ADMIN",
        settings=settings,
        expires_delta=timedelta(minutes=-5),
    )
    client.cookies.set(settings.cookie_name, expired)
    assert client.get("/api/me").status_code == 401

    valid = create_access_token(
        user_id=1,
        username="admin",
        role="ADMIN",
        settings=settings,
    )
    parts = valid.split(".")
    tampered_sig = parts[2][:-2] + ("AA" if not parts[2].endswith("AA") else "BB")
    tampered = f"{parts[0]}.{parts[1]}.{tampered_sig}"
    client.cookies.set(settings.cookie_name, tampered)
    assert client.get("/api/me").status_code == 401


def test_setter_cannot_access_any_admin_endpoint(client, test_env) -> None:
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])

    admin_calls = [
        ("GET", "/api/admin/setters"),
        ("POST", "/api/admin/setters", {"username": "setter99", "password": "Password123!"}),
        ("PATCH", "/api/admin/setters/setter2/status", {"is_active": False}),
        ("GET", "/api/admin/topics"),
        ("POST", "/api/admin/topics", {"name": "Blocked Topic"}),
        ("PATCH", "/api/admin/topics/1", {"is_active": False}),
        ("GET", "/api/admin/questions"),
        ("GET", "/api/admin/questions/1"),
        ("POST", "/api/admin/questions/1/approve"),
        ("POST", "/api/admin/questions/1/reject", {"reason": "Not valid"}),
        ("POST", "/api/admin/papers/generate", {"seed": 42}),
        ("GET", "/api/admin/papers"),
        ("GET", "/api/admin/papers/1"),
        ("POST", "/api/admin/papers/1/verify"),
        ("GET", "/api/admin/centres"),
        ("POST", "/api/admin/centres", {"centre_code": "C1", "name": "Centre 1", "address": "10 Main St", "city": "Bengaluru", "state": "Karnataka", "country": "India", "postal_code": "560001", "contact_person": "Coord", "contact_email": "c1@example.com", "contact_phone": "+919876543210"}),
        ("GET", "/api/admin/distributions"),
        ("GET", "/api/admin/key-release/roster"),
        ("GET", "/api/admin/key-release/sessions"),
        ("POST", "/api/admin/key-release/sessions", {"distribution_uid": "12345678-1234-1234-1234-123456789012"}),
        ("GET", "/api/admin/audit-logs"),
        ("GET", "/api/admin/generation-configs"),
        ("POST", "/api/admin/generation-configs", {"name": "Blocked", "num_papers": 1, "questions_per_paper": 2, "topic_quotas": {"1": 1, "2": 1}, "max_per_setter": 2}),
        ("POST", "/api/admin/batches/generate", {"config_public_id": "12345678-1234-1234-1234-123456789012"}),
        ("GET", "/api/admin/jobs"),
        ("GET", "/api/admin/batches"),
    ]
    for call in admin_calls:
        method, path = call[0], call[1]
        if method == "GET":
            res = client.get(path)
        elif method == "PATCH":
            res = client.patch(path, json=call[2])
        else:
            kwargs = {"json": call[2]} if len(call) > 2 else {}
            res = client.post(path, **kwargs)
        assert res.status_code == 403, f"Expected 403 for {method} {path}, got {res.status_code}"


def test_admin_cannot_use_setter_submission_endpoints(client, test_env) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.get("/api/questions/mine").status_code == 403
    res = client.post(
        "/api/questions",
        json={
            "topic_id": 1,
            "difficulty": "EASY",
            "text": "What does TLS stand for in network security?",
            "option_a": "Transport Layer Security",
            "option_b": "Transmission Link Service",
            "option_c": "Token Login Session",
            "option_d": "Tunnel Layer Socket",
            "correct_option": "A",
        },
    )
    assert res.status_code == 403


def test_unknown_api_route_returns_404_not_spa(client) -> None:
    resp = client.get("/api/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Not Found"
