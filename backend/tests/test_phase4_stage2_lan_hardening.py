"""Phase 4 Stage 4-2 verification: LAN device authentication, TLS PKI, CORS/Origin hardening, and active-exam admin host restriction."""

from __future__ import annotations

import re
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.main import create_app
from app.models import AuditLog, CentreDevice
from app.services.device_service import is_host_allowed_for_admin
from scripts.gen_local_certs import generate_lan_pki
from tests.conftest import BACKEND_DIR, login_client
from tests.test_phase3d_offline_cbt import _setup_released_exam_with_candidates


def test_centre_bound_device_enrolment_cross_centre_block_and_revocation(
    monkeypatch, client, seeded_db, issued_shares, test_env
) -> None:
    """Enforce centre-bound workstation tokens on candidate login and invalidate sessions on revoke."""
    # Set up Centre A with unlocked exam + roster
    centre_a, assignment_a, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=920
        )
    )
    a_pub = assignment_a["public_id"]
    c_a_pub = centre_a["public_id"]
    c_a_code = centre_a["centre_code"]

    # Create a second independent active Centre B
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    c_b_resp = client.post(
        "/api/admin/centres",
        json={
            "centre_code": "CEN-LAN-B",
            "name": "LAN Centre Bravo",
            "address": "22 LAN Drive",
            "city": "Bengaluru",
            "state": "Karnataka",
            "country": "India",
            "postal_code": "560002",
            "contact_person": "Bravo Lead",
            "contact_email": "bravo@example.org",
            "contact_phone": "+919876543299",
        },
    )
    assert c_b_resp.status_code == 201, c_b_resp.text
    c_b_pub = c_b_resp.json()["public_id"]

    # Enrol Device A1 on Centre A and Device B1 on Centre B
    dev_a_resp = client.post(
        f"/api/admin/centres/{c_a_pub}/devices",
        json={"device_label": "Lab-1 Seat-01"},
    )
    assert dev_a_resp.status_code == 201, dev_a_resp.text
    dev_a_data = dev_a_resp.json()
    raw_token_a = dev_a_data["enrolment_token"]
    assert raw_token_a.startswith("DEV1_")
    assert dev_a_data["token_prefix"] == raw_token_a[:12]

    dev_b_resp = client.post(
        f"/api/admin/centres/{c_b_pub}/devices",
        json={"device_label": "Lab-B Seat-01"},
    )
    assert dev_b_resp.status_code == 201
    raw_token_b = dev_b_resp.json()["enrolment_token"]

    # Listing devices never reveals plaintext token or token_hmac
    listed = client.get(f"/api/admin/centres/{c_a_pub}/devices")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert "enrolment_token" not in listed.json()[0]
    assert raw_token_a not in listed.text
    dev_row = seeded_db.scalar(
        select(CentreDevice).where(CentreDevice.public_id == dev_a_data["public_id"])
    )
    assert dev_row is not None and dev_row.token_hmac != raw_token_a

    # Setter RBAC rejected on device endpoints
    setter_client = TestClient(create_app())
    login_client(setter_client, "setter1", test_env["SEED_SETTER1_PASSWORD"])
    assert setter_client.get(f"/api/admin/centres/{c_a_pub}/devices").status_code == 403
    assert setter_client.post(
        f"/api/admin/centres/{c_a_pub}/devices", json={"device_label": "Rogue"}
    ).status_code == 403

    # Enable REQUIRE_DEVICE_ENROLMENT=true
    monkeypatch.setenv("REQUIRE_DEVICE_ENROLMENT", "true")
    get_settings.cache_clear()
    lan_app = create_app()
    cand_client = TestClient(lan_app)

    # 1. No device token -> 403 blocked
    no_dev = cand_client.post(
        "/api/cbt/login",
        json={
            "assignment_public_id": a_pub,
            "centre_code": c_a_code,
            "roll_number": "CAND-01",
            "passcode": "Pin1234!",
        },
        headers={"X-Client-Fingerprint": "pc-a1"},
    )
    assert no_dev.status_code == 403

    # 2. Cross-centre device token (Device B against Centre A) -> 403 blocked
    wrong_centre = cand_client.post(
        "/api/cbt/login",
        json={
            "assignment_public_id": a_pub,
            "centre_code": c_a_code,
            "roll_number": "CAND-01",
            "passcode": "Pin1234!",
        },
        headers={"X-Client-Fingerprint": "pc-a1", "X-Device-Token": raw_token_b},
    )
    assert wrong_centre.status_code == 403

    # 3. Valid Centre A device token -> 200 & question fetch succeeds
    ok_login = cand_client.post(
        "/api/cbt/login",
        json={
            "assignment_public_id": a_pub,
            "centre_code": c_a_code,
            "roll_number": "CAND-01",
            "passcode": "Pin1234!",
        },
        headers={"X-Client-Fingerprint": "pc-a1", "X-Device-Token": raw_token_a},
    )
    assert ok_login.status_code == 200, ok_login.text
    assert cand_client.get(
        "/api/cbt/questions/0",
        headers={"X-Client-Fingerprint": "pc-a1", "X-Device-Token": raw_token_a},
    ).status_code == 200

    # 4. Revoke Device A -> existing candidate session immediately invalidated + new login blocked
    rev = client.post(
        f"/api/admin/centres/{c_a_pub}/devices/{dev_a_data['public_id']}/revoke",
        json={"reason": "Suspected terminal tampering in Lab 1"},
    )
    assert rev.status_code == 200 and rev.json()["is_active"] is False

    assert cand_client.get(
        "/api/cbt/me",
        headers={"X-Client-Fingerprint": "pc-a1", "X-Device-Token": raw_token_a},
    ).status_code == 401
    relogin = cand_client.post(
        "/api/cbt/login",
        json={
            "assignment_public_id": a_pub,
            "centre_code": c_a_code,
            "roll_number": "CAND-01",
            "passcode": "Pin1234!",
        },
        headers={"X-Client-Fingerprint": "pc-a1", "X-Device-Token": raw_token_a},
    )
    assert relogin.status_code == 403


def test_strict_lan_origin_security_headers_cookie_flags_and_active_exam_admin_host_guard(
    monkeypatch, client, seeded_db, issued_shares, test_env
) -> None:
    """Verify strict LAN origin guard on all mutations, security headers, Secure cookies, and admin host restriction."""
    monkeypatch.setenv("LAN_STRICT_ORIGIN_CHECK", "true")
    monkeypatch.setenv("COOKIE_SECURE", "true")
    monkeypatch.setenv("CORS_ORIGINS", "https://centre.exam.local")
    get_settings.cache_clear()

    hardened_app = create_app()
    with TestClient(hardened_app, base_url="https://centre.exam.local") as h_client:
        # Allowed origin succeeds + carries hardened security headers & Secure cookie
        login_res = h_client.post(
            "/api/auth/login",
            json={
                "username": test_env["SEED_ADMIN_USERNAME"],
                "password": test_env["SEED_ADMIN_PASSWORD"],
            },
            headers={"Origin": "https://centre.exam.local"},
        )
        assert login_res.status_code == 200
        assert login_res.headers.get("x-content-type-options") == "nosniff"
        assert login_res.headers.get("x-frame-options") == "DENY"
        assert login_res.headers.get("referrer-policy") == "no-referrer"
        assert "no-store" in login_res.headers.get("cache-control", "")
        assert "default-src 'self'" in login_res.headers.get("content-security-policy", "")
        set_cookie = login_res.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie and "Secure" in set_cookie and "SameSite=lax" in set_cookie

        # Regression: cross-origin POST to auth & admin endpoints blocked (previously only /api/cbt checked Origin)
        rogue_auth = h_client.post(
            "/api/auth/logout",
            headers={"Origin": "https://attacker.example"},
        )
        assert rogue_auth.status_code == 403

        rogue_admin = h_client.post(
            "/api/admin/centres",
            json={},
            headers={"Origin": "https://attacker.example"},
        )
        assert rogue_admin.status_code == 403

    # Restore plain HTTP cookie setting for the shared http://testserver fixture
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("LAN_STRICT_ORIGIN_CHECK", "false")
    get_settings.cache_clear()

    # Active-exam admin host restriction
    assert is_host_allowed_for_admin("192.168.10.25", ("192.168.10.0/24",)) is True
    assert is_host_allowed_for_admin("192.168.20.25", ("192.168.10.0/24",)) is False

    # Setup an unlocked DECRYPTED exam and transition assignment to ACTIVE
    _c, assignment, _b, _p, _pkg, _rel, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=921
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tr = client.post(
        f"/api/admin/assignments/{assignment['public_id']}/transition",
        json={"target_status": "ACTIVE", "reason": "Start exam session"},
    )
    assert tr.status_code == 200, tr.text

    monkeypatch.setenv("RESTRICT_ADMIN_DURING_EXAM", "true")
    monkeypatch.setenv("ADMIN_ALLOWED_HOSTS", "10.250.250.10")
    get_settings.cache_clear()

    restricted_app = create_app()
    with TestClient(restricted_app) as r_client:
        login_client(r_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        blocked = r_client.get("/api/admin/centres")
        assert blocked.status_code == 403
        assert "restricted during an active exam" in blocked.json()["detail"].lower()

    # Allowed admin host succeeds during active exam window
    monkeypatch.setenv("ADMIN_ALLOWED_HOSTS", "testclient,127.0.0.1")
    get_settings.cache_clear()
    allowed_app = create_app()
    with TestClient(allowed_app) as a_client:
        login_client(a_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        assert a_client.get("/api/admin/centres").status_code == 200

    blocked_audit = seeded_db.scalar(
        select(AuditLog).where(AuditLog.event_type == "ADMIN_HOST_BLOCKED")
    )
    assert blocked_audit is not None


def test_local_ca_and_san_certificate_generation_and_built_frontend_has_no_external_urls(
    tmp_path,
) -> None:
    """Verify generated Root CA signs server SAN cert offline and built UI assets have zero CDN/analytics links."""
    paths = generate_lan_pki(
        output_dir=tmp_path / "certs",
        centre_code="CEN-TEST",
        lan_ips=("127.0.0.1", "192.168.50.10"),
        hostnames=("localhost", "centre50.exam.local"),
        server_days=90,
    )
    ca_cert = x509.load_pem_x509_certificate(paths["ca_cert"].read_bytes())
    srv_cert = x509.load_pem_x509_certificate(paths["server_cert"].read_bytes())

    # Verify server cert was cryptographically signed by our local CA
    ca_cert.public_key().verify(
        srv_cert.signature,
        srv_cert.tbs_certificate_bytes,
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    san = srv_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns_names = san.get_values_for_type(x509.DNSName)
    ip_addrs = [str(ip) for ip in san.get_values_for_type(x509.IPAddress)]
    assert "centre50.exam.local" in dns_names
    assert "192.168.50.10" in ip_addrs

    # Verify built frontend dist has zero external CDN, font, or analytics URLs
    dist_dir = BACKEND_DIR.parent / "frontend" / "dist"
    assert (dist_dir / "index.html").is_file()
    ext_url_re = re.compile(r"https?://[^\s\"'<>]+")
    ignored_prefixes = (
        "http://www.w3.org/",
        "https://www.w3.org/",
        "http://fb.me/",
        "https://react.dev",
        "https://reactjs.org",
    )
    for asset_file in dist_dir.rglob("*"):
        if asset_file.is_file() and asset_file.suffix in {".html", ".js", ".css"}:
            content = asset_file.read_text(encoding="utf-8", errors="ignore")
            for match in ext_url_re.findall(content):
                assert match.startswith(ignored_prefixes), (
                    f"Unexpected external URL {match} found in built asset {asset_file}"
                )
