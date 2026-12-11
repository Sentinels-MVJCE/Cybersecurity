# Authentication, Authorization & Session Security — CYPHER PAPER

CYPHER PAPER enforces layered authentication tailored to each trust zone: Password + `HttpOnly` JWT for staff, RFC 6238 TOTP Step-Up for high-risk Admin operations, Shamir share custodian binding for key release, and isolated terminal/cookie auth for CBT candidates.

---

## 1. Unified Role Model (`USER` Roles)

Historically migrated in `0002_role_merge_topics_and_security.py`, staff accounts operate under two clean roles in `users.role`:

| Role | Scope & Permissions | Restrictions |
|---|---|---|
| `SETTER` | Select/create topics, author/edit own `DRAFT`/`REJECTED`/`PENDING` questions, trigger decoy Share leak report on own questions, view restricted quarantine messages, submit replacement questions for assigned `SetterReplacementRequest`. | Cannot see Admin dashboards, batch configs, other setters' papers, leak investigation evidence, audit logs, or unlock/approve replacements. Cannot pass `require_admin`. |
| `ADMIN` | Unified Admin / Trustee role managing setters, topics, question approvals, Phase 2 batch generation, centres, sessions, assignments, `SEP3B` packaging, release orchestration, leak investigations, quarantine, recovery, audit logs, and TOTP step-up. | Sensitive key-release / answer-key decryption additionally requires an active `KeyCustodian` record (`share_index` 1–5) plus valid Shamir share submission from 3 distinct custodians. During active exams, `RESTRICT_ADMIN_DURING_EXAM=true` restricts access by client host (`ADMIN_ALLOWED_HOSTS`). |

---

## 2. Staff Authentication & Session Lifecycle

- **Password Hashing:** Argon2id via `argon2-cffi` (`backend/app/core/auth.py`). Fails fast at startup if `JWT_SECRET_KEY` is missing or shorter than 16 characters.
- **JWT Storage:** Signed `HS256` token (default `JWT_EXPIRE_MINUTES=30`) carrying `sub` (username), `role`, `uid`, and `sid` (`UserSession.public_id`).
- **Cookie Security:** Delivered strictly inside an `HttpOnly`, `SameSite` (`lax` default) cookie (`COOKIE_SECURE=true` recommended over HTTPS/Render), never stored in browser `localStorage`.
- **Server-Side Session Revocation:** Every request passing `get_current_user` checks `UserSession.is_active` and revocation state (`revoked_at`). Logging out (`/api/auth/logout`) or changing passwords (`/api/auth/change-password`) immediately revokes active `UserSession` and `AdminEditToken` records.

---

## 3. Admin Paper-Edit Step-Up (RFC 6238 TOTP)

To deter password-only impersonation of an Admin by insiders, sensitive mutations require a fresh two-factor challenge even when already logged in ([admin-edit-stepup.md](admin-edit-stepup.md)):

- **TOTP Parameters:** RFC 6238 (`HMAC-SHA1`, 6 digits, 30-second step, `+/-1` step window), replay-protected via `AdminTotpCredential.last_used_step`.
- **Encrypted Secret Storage:** TOTP Base32 secrets are encrypted at rest with AES-256-GCM + HKDF-SHA256 bound to `user_id` and `username`. Enrollment generates **8 one-time recovery codes** stored exclusively as Argon2id hashes.
- **Scoped Edit Token (`X-Admin-Edit-Token`):** Issued by `POST /api/admin/stepup/issue` upon verifying **Admin Password + valid TOTP (or unused recovery code)**. Stored as an HMAC-SHA256 hash in `admin_edit_tokens`, strictly bound to:
  1. `user_session_id` (Admin's active JWT session `sid`)
  2. `scope_type` (`PAPER`, `PAPER_CAP`, or `INVESTIGATION`)
  3. `paper_id` or `target_ref` (e.g., `case_public_id`)
  4. Short TTL (`STEPUP_TOKEN_TTL_SECONDS`, default `600` seconds) and held solely in React memory.

```mermaid
sequenceDiagram
    participant AdminUI as Admin Browser (React Memory)
    participant API as FastAPI (/api/admin/stepup/* & Protected Routes)
    participant DB as SQLite (UserSession, AdminTotpCredential, AdminEditToken)

    AdminUI->>API: POST /api/auth/login (username + password)
    API->>DB: Verify Argon2id password + Create UserSession (sid)
    API-->>AdminUI: Set HttpOnly JWT Cookie (role=ADMIN, sid)

    AdminUI->>API: POST /api/admin/stepup/issue (password + TOTP/recovery code + scope)
    API->>DB: Decrypt TOTP secret in RAM, check replay step, check StepupAttemptCounter
    API->>DB: Store HMAC-SHA256 of ephemeral edit token bound to sid + scope
    API-->>AdminUI: Return short-lived edit token (kept in JS memory only)

    AdminUI->>API: Protected mutation + Header X-Admin-Edit-Token
    API->>DB: Verify JWT sid matches token session, scope, target_ref & expiry
    API-->>AdminUI: 200 OK + Attribution logged in QuestionEditHistory / AuditLog
```

---

## 4. Candidate CBT & Workstation Authentication

Candidates do **not** have `users` accounts:

1. **Pre-Exam Roster Provisioning:** Admin provisions `ExamCandidate` rows per assignment with unique `roll_number` and one-time passcodes hashed via Argon2id.
2. **Workstation Enrolment (Optional / LAN Hardened):** When `REQUIRE_DEVICE_ENROLMENT=true`, `/api/cbt/login` additionally validates an enrolled `CentreDevice` token (`X-Device-Token` header or cookie, `DEV1_...` stored as HMAC-SHA256) bound to that `exam_centre_id`.
3. **Single-Session Binding:** Successful login sets an `HttpOnly` signed candidate session cookie bound to `X-Client-Fingerprint` (`CandidateSession`). Re-logging in revokes or blocks stale sessions unless explicitly cleared.
4. **Lock Enforcement (`423 Locked`):** If the session transitions to `LEAK_LOCKED`, all CBT delivery, autosave, and submit routes return HTTP `423` while preserving already saved answers.
