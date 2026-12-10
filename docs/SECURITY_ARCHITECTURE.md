# Security Architecture & Audit Report

## 1. Trust Boundaries & Role Inventory
| Surface | Role / Gate | Trust & Storage Posture |
|---|---|---|
| `/api/auth/*`, `/api/topics`, `/api/questions` | SETTER / ADMIN | Argon2id password hashing; 30-min HS256 JWT in `HttpOnly`, `SameSite=lax` (and `Secure` when `COOKIE_SECURE=true`) cookie; zero internal DB IDs exposed on Setter responses. |
| `/api/admin/*` | ADMIN (+ `KeyCustodian` on share routes) | Unified Admin/Trustee RBAC; sensitive release/answer-key share collection additionally gated by active `KeyCustodian` slot ownership; optionally restricted by client host/CIDR during active exam windows (`RESTRICT_ADMIN_DURING_EXAM=true`). |
| `/api/cbt/*` | Candidate (`CandidateSession` + optional `CentreDevice`) | Per-candidate passcode verified via Argon2id; single active session bound via `HttpOnly` HMAC cookie + `X-Client-Fingerprint` + optional centre-bound enrolled `CentreDevice` (`X-Device-Token` / `cbt_device_token`). Never exposes answer keys, seeds, or other candidates' state. |
| Storage & Keys | Process Memory vs Disk | Master private key reconstructed solely in RAM from 3-of-5 Shamir shares (`bytearray` zeroized in `finally`). Encrypted SEP3B packages (`AES-256-GCM` + `X25519` + `HKDF-SHA256` + `Ed25519` manifest signature), sealed answer keys, backups, and sync bundles bind AAD context `(centre, session, assignment, paper, package, version)`. |

## 2. Security Audit Findings & Hardening Applied (Stage 4-2)
- **Strict LAN Origin Guard Scope (Fixed — `TESTED-AUTOMATED`):** Previously `LAN_STRICT_ORIGIN_CHECK` only protected `/api/cbt/*`. Extended to a global middleware in `backend/app/main.py` blocking mismatched `Origin` headers on all `POST`/`PUT`/`PATCH`/`DELETE` requests (`403`) plus tightened CORS methods/headers and response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Content-Security-Policy`, `Cache-Control: no-store`).
- **Terminal Access Control (Fixed — `TESTED-AUTOMATED`):** Added centre-bound workstation enrolment (`CentreDevice`, migration `0009`), one-time token issuance with HMAC-SHA256 storage, and immediate session invalidation on device revocation.
- **Active-Exam Admin Host Guard (Fixed — `TESTED-AUTOMATED`):** Added `RESTRICT_ADMIN_DURING_EXAM` + `ADMIN_ALLOWED_HOSTS` allowlisting (IPs/CIDRs) enforced inside `require_admin` and audited via `ADMIN_HOST_BLOCKED`.
- **Two-DB Sync Verification (Fixed — `TESTED-AUTOMATED`):** Added full Ed25519/AES-GCM/record-SHA256/roster/question/audit-chain verification before central writes, isolated offline audit logs into `imported_audit_logs`, and preserved finalized submissions & unresolvable conflicts in `sync_conflicts`.

## 3. Dependency & Secret Scan Findings
- **Python Environment (`pip check`):** `No broken requirements found` (`fastapi 0.166.0`, `cryptography 46.0.7`, `argon2-cffi 23.1.0`, `SQLAlchemy 2.1.10`, `alembic 1.20.1`). Online vulnerability DB tool (`pip-audit`) not installed in offline venv (`UNTESTED` against live CVE index).
- **Node/Frontend (`npm audit --json`):** 8 reported advisories (`2 critical, 2 high, 4 moderate`): `vitest` / `vite` / `esbuild` advisories affect build/test devDependencies only; `react-router` (v6.28.0) carries upstream advisories (ReDoS/SSR redirect) — flagged for upgrade review (`TESTED-AUTOMATED` audit check; mitigation requires major/minor package bump outside scope).
- **Repository & Built Assets Scan:** Zero external CDN/font/analytics URLs in `frontend/dist/`. `.env`, `.custodian_shares.json`, `*.db`, `certs/`, and `*.pem`/`*.key` remain gitignored.

## 4. Honest Residual Risks & Runtime Limits
- **Compromised Candidate Workstation / Screen Capture:** Device tokens authenticate enrolled terminals, not physical hardware integrity; a compromised candidate browser/OS or camera remains out of scope for web software.
- **Physical Access & Host Memory Inspection:** Python immutable `bytes` objects and OS swap cannot guarantee complete RAM scrubbing against cold-boot or root memory dumps (`bytearray` buffers are wiped best-effort).
- **Offline Host Clock Manipulation:** Offline exam start/end enforcement relies on local OS clock correctness (MITM/NTP tampering on the local host without hardware TPM/attestation cannot be detected offline).
- **Custodian Collusion / LAN MitM without CA Pinning:** 3-of-5 collusion reconstructs the master key by design; candidate PCs must pre-install `ca-cert.pem` to defeat active LAN TLS interception.
