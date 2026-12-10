# Admin Paper-Edit Step-Up Verification and Attribution

> **Security Framing:** This control is a **deterrent and forensic attribution trail**, not proof of who leaked an examination question. It prevents a user (such as a Setter who obtains an Admin's password) from stealthily editing or inserting paper questions without the Admin's second factor, while recording structured attribution metadata on every change.

---

## 1. Threat Model

- **Protected Asset:** Approved paper contents (`Paper`, `PaperQuestion`, `Question`) and leak-lock unlock approvals (`unlock-with-replacement`, `unlock-false-alarm`).
- **Primary Threat Mitigated:** Password-only impersonation of an Administrator account by an insider (e.g., a Setter who shoulder-surfs or steals the Admin password).
- **Non-Goals / Out of Scope:**
  - Does **not** stop a malicious or colluding Administrator who possesses both their password and TOTP authenticator device (or recovery codes).
  - Does **not** require step-up for emergency **Manual Lock Paper** (`POST /api/admin/papers/{id}/lock`, `/api/admin/batch-papers/{pub}/lock`) so containment stays immediate (the manual lock is still fully audited with session/user attribution).
  - Does **not** require custodian 3-of-5 Shamir shares—step-up uses TOTP / recovery codes only.

---

## 2. RFC 6238 TOTP & Recovery Code Handling

- **Scope:** ADMIN accounts only. Setters keep their existing single-factor workflow and **never** accept `X-Admin-Edit-Token` headers.
- **TOTP Parameters:** RFC 6238 (`HMAC-SHA1`, 6 digits, 30-second step, `+/-1` step window).
- **At-Rest Confidentiality:** TOTP secrets (160-bit Base32) are encrypted with AES-256-GCM + HKDF-SHA256 (`seal_blob_with_hkdf_key`, AAD bound to `user_id` and `username`), decrypted only in a wipeable `bytearray` during verification/confirmation, and zeroed immediately in `finally`.
- **Single-Display Enrollment:** `otpauth://` URI is returned once at enrollment start and never returned via any endpoint afterward. Confirmation requires one valid TOTP code and issues **8 one-time recovery codes** shown once and persisted strictly as **Argon2id hashes**.
- **Replay Protection:** `AdminTotpCredential.last_used_step` prevents reuse of any TOTP code within the same or earlier time-step window (`matched_step <= last_used_step` is rejected).

---

## 3. Step-Up Edit Token Rules

- **Verification:** Requires Admin **password AND valid TOTP code** (or unused recovery code), re-entered even within an already-logged-in session. Password alone is rejected (`401`).
- **Generic Failure Responses:** External responses never reveal whether the password or second factor failed (`"Invalid step-up credentials"`). Repeated failures increment per-account and per-IP `StepupAttemptCounter` records (`STEPUP_MAX_ATTEMPTS`, `STEPUP_LOCKOUT_SECONDS`), raising HTTP `429` upon lockout and auditing `STEPUP_FAILED`.
- **Token Binding & Storage:**
  - Stored only as a server-keyed **HMAC-SHA256 digest** (`admin_edit_tokens.token_hash`).
  - **Paper-scoped:** Bound to one target `paper_id` (`scope_type=PAPER`), or `PAPER_CAP` specifically when modifying `PAPER_QUESTION_CAP`. A token issued for Paper A is rejected (`403`) on Paper B.
  - **Session-bound:** Bound to the issuing `UserSession.public_id` (`sid` claim in the Admin JWT).
  - **Expiry & Revocation:** Short-lived (`STEPUP_TOKEN_TTL_SECONDS`, default `600` seconds / 10 minutes), stored in React memory only (never `localStorage`), and immediately revoked upon `/api/auth/logout`, session revocation, or `/api/auth/change-password`.

---

## 4. Attribution, Edit History, and Spoofable Fingerprints

Every `Question` carries:
- `author_user_id`, `acting_session_id`, `source_ip`, `device_fingerprint`, `created_via` (`SETTER` | `ADMIN_STEPUP`).

Because updates overwrite live question fields, `question_edit_history` preserves an **append-only** ledger (`INSERT`, `EDIT`, `DELETE` with `question_id`, `paper_id`, and all five attribution fields + UTC timestamp). **No question text, options, or answers** are ever written to `question_edit_history` or `audit_logs`.

- **`source_ip`:** Captured from the server-side TCP socket (`request.client.host`). `X-Forwarded-For` is ignored unless `TRUST_PROXY_HEADERS=true` is explicitly configured for a trusted reverse proxy.
- **`device_fingerprint`:** Derived from client-supplied request headers (`X-Client-Fingerprint` / `X-Device-Fingerprint`). Because HTTP headers can be forged or omitted by a client, **`device_fingerprint` is strictly an investigative hint, never cryptographic proof.**

---

## 5. Paper Limits

- **Per-Setter Limit:** Enforced against existing `max_per_setter` (batch config or default **`6`**). Counts all questions on the paper attributed to that author.
- **Per-Paper Question Cap (`PAPER_QUESTION_CAP`):** Default **`90`** (matching Phase 2's 90-question paper standard). Counts **both** `SETTER` and `ADMIN_STEPUP` additions on the paper—Admins never bypass the cap.
- **Atomic Failure:** Exceeding either limit rolls back the entire transaction with a clear audited `409` message (`"Setter <name> exceeded limit N/M"` or `"Paper cap exceeded N/M"`). Raising the runtime cap via `PUT /api/admin/settings/paper-question-cap` requires a `PAPER_CAP`-scoped step-up token and writes `PAPER_QUESTION_CAP_UPDATED`.

---

## 6. Anomaly Flags (`SUSPICIOUS_EDIT`) & False Positives

Each anomaly flag logs a `SUSPICIOUS_EDIT` audit event and surfaces an Admin dashboard alert flagged `NEEDS_INVESTIGATION`. Flags are investigative signals and **never block edits by themselves**:

| Reason Code | Trigger Condition | Baseline / False-Positive Notes |
| --- | --- | --- |
| `NEW_DEVICE_OR_IP` | Edit arrives from an IP or non-empty device fingerprint not previously seen in that Admin's prior sessions | **Skipped during the Admin's first `ANOMALY_BASELINE_SESSIONS` (default `3`) sessions.** DHCP/VPN/mobile IP changes can trigger false positives. |
| `CONCURRENT_ADMIN_SESSION` | Another active `UserSession` exists for the same Admin account from a different IP or device fingerprint | Multi-device admin workflows (desktop + laptop) trigger this legitimately. |
| `MATCHES_SETTER_SESSION` | Admin session IP or device fingerprint matches any `SETTER` session in the last `ANOMALY_SETTER_LOOKBACK_DAYS` (default `7`) days | **Shared office Wi-Fi / campus NAT / localhost** will share a public IP between Setters and Admins, producing expected false positives. |
| `BURST` | More than `ANOMALY_BURST_MAX_ADDITIONS` (default `5`) `ADMIN_STEPUP` inserts in `ANOMALY_BURST_WINDOW_SECONDS` (default `600`s) from one session | Bulk legitimate paper authoring can trigger this when inserting >= 6 questions rapidly. |

---

## 7. Configuration Reference

| Variable | Default | Description |
| --- | --- | --- |
| `STEPUP_TOKEN_TTL_SECONDS` | `600` | Step-up edit token lifetime (seconds) |
| `STEPUP_MAX_ATTEMPTS` | `5` | Failed step-up attempts before lockout |
| `STEPUP_LOCKOUT_SECONDS` | `300` | Step-up lockout cooldown (seconds) |
| `PAPER_QUESTION_CAP` | `90` | Max total questions allowed per paper (`SETTER` + `ADMIN_STEPUP`) |
| `TRUST_PROXY_HEADERS` | `false` | Honor `X-Forwarded-For` only when behind a trusted proxy |
| `ANOMALY_BASELINE_SESSIONS` | `3` | Initial admin sessions exempt from `NEW_DEVICE_OR_IP` |
| `ANOMALY_SETTER_LOOKBACK_DAYS` | `7` | Setter session lookback window for `MATCHES_SETTER_SESSION` |
| `ANOMALY_BURST_MAX_ADDITIONS` | `5` | Max inserts in window before `BURST` fires on `N+1` |
| `ANOMALY_BURST_WINDOW_SECONDS` | `600` | Burst evaluation sliding window (seconds) |

---

## 8. Plain-Language Security Limits

1. **Dual-factor compromise:** If an attacker obtains **both** an Admin's password **and** their physical TOTP device (or an unused recovery code), the system cannot distinguish them from the legitimate Admin and cannot prevent unauthorized edits.
2. **Admin collusion:** A legitimate Admin who intentionally inserts, alters, or approves leaked content cannot be stopped by step-up alone; this control provides an attribution record (`user`, `session`, `IP`, `timestamp`), not prevention against a rogue custodian.
3. **Attribution is not leak proof:** Even if an audit trail proves an Admin or Setter edited a question in a given session, it does **not** prove who photographed, memorized, or shared that question outside the system.
