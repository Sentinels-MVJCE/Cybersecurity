# Security Model & Threat Boundaries — CYPHER PAPER

**CYPHER PAPER** follows data-centric security, least privilege, threshold key custody, tamper-evident auditing, and transparent reporting of residual risk. See also the root [Security Policy](../SECURITY.md) and Phase 4 audit details in [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md).

---

## 1. Trust Boundaries

| Boundary | Enforcement Mechanism | Primary Assets Protected |
|---|---|---|
| **Browser <-> FastAPI Origin** | Global `lan_strict_origin_check` middleware validating `Origin` against `CORS_ORIGINS` on mutations; strict `Content-Security-Policy` (`default-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on `/api/*`. | Anti-CSRF, zero external asset exfiltration, zero CDN coupling. |
| **User Session & RBAC** | Argon2id password verification, HS256 JWT (30-min default) stored in `HttpOnly`, `SameSite` cookie, active `UserSession` validation (`sid` claim), and role checks (`require_admin`, `require_setter`). | Prevents cross-role escalation, token replay after logout, and XSS token theft. |
| **Admin Paper Edit / Unlock / Investigation** | Secondary RFC 6238 TOTP factor re-verified alongside Admin password to mint a 10-minute session-bound, target-scoped `AdminEditToken` (`X-Admin-Edit-Token`). | Protects against password-only Admin compromise by insiders. |
| **Custodian Key Release** | `KeyCustodian` slot verification bound to distinct authenticated `ADMIN` users + Base32 centre code verifier + 3-of-5 Shamir shares held strictly in process RAM. | Prevents any single Admin from independently decrypting papers or answer keys. |
| **Candidate CBT & LAN Terminal** | Candidate passcode (Argon2id), single active `CandidateSession` HMAC cookie, client fingerprint binding, optional enrolled `CentreDevice` token (`DEV1_...` stored as HMAC-SHA256), zero answer keys in payloads. | Stops cross-seat login sharing, unauthorized browser terminals, and answer leakage. |
| **Central Sync Boundary** | Pre-write verification of Ed25519 signature, AES-256-GCM tag, AAD context, per-record SHA-256, roster/question membership, and offline `AuditLog` hash chain continuity. | Prevents forged/tampered offline bundles from corrupting central records or central audit history. |

---

## 2. Hash-Chained Audit Ledger (`audit_logs` & `imported_audit_logs`)

Every security-critical action appends an entry inside `backend/app/security/audit.py`:

- **Canonical Chain Computation:** Starts from `GENESIS_HASH = "0" * 64`; each entry hashes `prev_hash`, sequence index, UTC timestamp, event type, actor, and canonical JSON details using SHA-256 (`entry_hash`).
- **Central vs. Offline Chain Isolation:** Offline centre audit chains remain independently verifiable and are imported post-exam into `imported_audit_logs` so central `audit_logs` chain continuity is never broken.
- **No Sensitive Data in Audit Payloads:** Question text, options, correct answers, TOTP secrets, Shamir shares, DEKs, raw Base32 codes, and PII contact values (`contact_email`, `contact_phone`) are never logged.

---

## 3. Brute-Force & Abuse Controls

- **Step-Up Authentication:** `StepupAttemptCounter` locks out after `STEPUP_MAX_ATTEMPTS` (default `5`) for `STEPUP_LOCKOUT_SECONDS` (default `300`s) per account and client IP, generating `STEPUP_FAILED` Admin alerts with generic external error text (`"Invalid step-up credentials"`).
- **Centre Release Code Validation:** `AuthAttemptCounter` enforces per-assignment, per-user, and per-IP rate limiting/lockout on invalid `V1-...` authorization codes.
- **Candidate CBT Login & Leak Reports:** Dedicated `CandidateAttemptCounter` and configurable report window throttling (`LEAK_REPORT_MAX_PER_WINDOW`, `LEAK_REPORT_WINDOW_SECONDS`) mitigate spam or credential stuffing.
- **Reverse-Proxy IP Limitation (Documented):** When `TRUST_PROXY_HEADERS=true` is enabled (e.g. behind Render), Admin/Setter login and Step-Up attempt counters extract the leftmost `X-Forwarded-For` client IP, whereas candidate CBT login (`cbt.py`) and Phase 3C release checks (`releases.py`) currently read `request.client.host`. Behind a reverse proxy, failed CBT or release attempts from different visitors share the proxy IP bucket (`5 attempts / 300s`).

---

## 4. Safeguards & Explicit Non-Proof Policy

- **Non-Destructive Forensics:** Audit events, leak reports, investigation cases, `QuestionVersionFingerprint`, `EncryptedAnswerBackup`, `CompromisedQuestionHistory`, and evidence vault entries have no delete or destructive edit routes.
- **Indicator Framing:** Similarity ratios, proxy-edit IP overlaps (`MATCHES_SETTER_SESSION`), setter concentration counts, and `4! = 24` option permutation matches are explicitly surfaced as **investigative indicators**—never proof of guilt or automated punishment.

---

## 5. Honest Residual Security Boundaries

1. **Physical / Analog Exfiltration:** No software control can observe or prevent off-screen photography, printed paper leaks, verbal transmission, or human memorization.
2. **Quarantine Scope:** Marking a question `QUARANTINED` or `PERMANENTLY_BLOCKED` stops controlled future generation and revokes unreleased packages; it cannot recall previously downloaded or externally shared copies.
3. **Python Process Memory:** Python `bytes` objects are immutable and governed by GC; CYPHER PAPER stores transient keys/shares in `bytearray` and zeros them in `finally` blocks, reducing exposure windows without claiming hardware-level secure enclaves against root dumps or OS swap.
4. **Offline Host Clock Trust:** Offline exam windows enforce checks against the centre host's local UTC clock (`RESTRICT_ADMIN_DURING_EXAM`, `start_utc`/`end_utc`). NTP sync prior to air-gapping is operationally mandatory because local clock changes lack hardware attestation.
5. **Dual-Factor Admin / 3-Custodian Collusion:** Possession of both Admin password + TOTP device, or collusion of >= 3 out of 5 custodians, operates within valid authorized protocol capabilities by design.
