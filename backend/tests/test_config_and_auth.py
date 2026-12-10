"""Tests for environment fail-fast config, JWT cookies, and RBAC enforcement."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.auth import create_access_token
from app.core.config import get_seed_settings, get_settings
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


def test_login_sets_httponly_cookie_and_never_returns_password(client, test_env) -> None:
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
    assert "password" not in body
    assert "password_hash" not in body

    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "access_token=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    me_resp = client.get("/api/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "admin"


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
        ("GET", "/api/admin/questions"),
        ("GET", "/api/admin/questions/1"),
        ("POST", "/api/admin/questions/1/approve"),
        ("POST", "/api/admin/questions/1/reject", {"reason": "Not valid"}),
        ("POST", "/api/admin/papers/generate", {"seed": 42}),
        ("GET", "/api/admin/papers"),
        ("GET", "/api/admin/papers/1"),
        ("POST", "/api/admin/papers/1/verify"),
    ]
    for call in admin_calls:
        method, path = call[0], call[1]
        if method == "GET":
            res = client.get(path)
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

    spa_resp = client.get("/")
    assert spa_resp.status_code == 200
    assert "SentinelExam" in spa_resp.text
