# Offline Centre Server LAN Setup & Security Checklist

## 1. Local Offline PKI & SAN TLS Certificates
1. Generate a local Root CA and per-centre server certificate binding the LAN IP and hostname:
   ```powershell
   cd backend
   .\.venv\Scripts\python.exe scripts\gen_local_certs.py `
     --out-dir ..\certs `
     --centre-code CTR-LAN-01 `
     --lan-ip 192.168.10.10 `
     --hostname centre01.exam.local `
     --server-days 90
   ```
2. Distribute only `ca-cert.pem` (NEVER `ca-key.pem` or `server-key.pem`) to candidate workstations' OS/browser trust stores.
3. Configure Uvicorn with `--ssl-keyfile ..\certs\server-key.pem --ssl-certfile ..\certs\server-cert.pem` and set `COOKIE_SECURE=true`, `LAN_STRICT_ORIGIN_CHECK=true`, and explicit `CORS_ORIGINS`.
4. Rotate server certificates before `server-days` expiry (default 90 days) by re-running `gen_local_certs.py`.

## 2. Firewall Rules (LAN Isolation)
- **Inbound:** Allow `TCP 8443` (HTTPS SPA + API) ONLY from the exam lab VLAN subnet (`192.168.10.0/24`) and restrict `/api/admin/*` hosts via `ADMIN_ALLOWED_HOSTS`. Deny all other inbound ports.
- **Outbound:** Default **DENY ALL** outbound internet traffic from the centre server and candidate workstations during active examinations.
- **Zero Internet Verification:** Built frontend assets (`frontend/dist/`) are served locally with a strict `Content-Security-Policy` (`default-src 'self'`).

## 3. Workstation Enrolment (`CentreDevice`)
1. From Admin UI (`Centres -> Centre Detail -> Enrolled LAN Workstations`), register each exam seat label.
2. Deliver the one-time `DEV1_...` token to the workstation (stored server-side as HMAC-SHA256 only).
3. Set `REQUIRE_DEVICE_ENROLMENT=true`. Revoke compromised terminals immediately via the UI to invalidate active sessions bound to that terminal.

## 4. Pre-Exam Provisioning Checklist
- [ ] Run `alembic upgrade head` (`0009_phase4_lan_device_auth`) and verify integrity.
- [ ] Sync SEP3B encrypted package to centre store and run offline readiness (`READY_FOR_OFFLINE_EXAM`).
- [ ] Verify NTP clock sync immediately prior to air-gapping the centre server (note: offline host clock lacks external cryptographic time attestation).
- [ ] Verify custodian registry (`KeyCustodian`) and issue the single-use Base32 `V1-...` centre authorization code.
- [ ] Disconnect internet uplinks and test one dry-run workstation login before opening the hall.
