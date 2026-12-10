# Phase 3A-1: Exam Centres & Examination Assignment Architecture

## 1. Scope
Phase 3A-1 implements **Examination Centre Management** and **Examination Assignment Scheduling** on top of the Phase 1–2 platform, preserving unified Admin/Trustee RBAC, Shamir 3-of-5 release, split paper manifests, and the hash-chained audit log. Packaging, downloadable bundles, readiness checks, Base32 unlock codes, offline storage, candidate delivery, and centre credentials are intentionally deferred to Phase 3A-2+.

## 2. Data Model (`0004_phase3a1_centres_assignments`)
- **`exam_centres` (`ExamCentre`)**: Extended safely from Phase 1/2 (`code -> centre_code`, `location -> city`) with opaque `public_id` (UUID4), immutable uppercase `centre_code`, `name`, `address`, `city`, `state`, `country`, `postal_code`, `contact_person`, `contact_email`, `contact_phone`, `is_active`, `created_at`, `updated_at`, `created_by`, and `updated_by`. Hard deletes are disabled; centres are deactivated/reactivated instead.
- **`exam_sessions` (`ExamSession`)**: `public_id`, `title`, `exam_date`, `start_utc`, `end_utc`, `timezone` (IANA name), `duration_minutes`, `created_by`, `updated_by`, `created_at`, `updated_at`.
- **`centre_exam_assignments` (`CentreExamAssignment`)**: `public_id`, `exam_session_id`, `batch_id`, `paper_id`, `centre_id`, `status` (`DRAFT | SCHEDULED | ACTIVE | COMPLETED | CANCELLED | REVOKED`), optional validated `release_policy_json`, immutable `paper_content_hash_snapshot` and `manifest_hash_snapshot` captured at assignment creation, `created_by`, `updated_by`, `revoked_by`, `revoked_at`, `revoke_reason`, timestamps.
  - **Partial unique index**: `ix_uq_active_assignment_session_paper_centre` enforces at most one non-terminal (`DRAFT`, `SCHEDULED`, `ACTIVE`) assignment per `(exam_session_id, paper_id, centre_id)` while allowing re-assignment after `REVOKED` or `CANCELLED`.
- **`assignment_status_history` (`AssignmentStatusHistory`)**: Append-only audit trail recording `assignment_id`, `from_status`, `to_status`, `actor_id`, `actor_username`, `reason`, and `changed_at`.

## 3. Assignment Status State Machine
```
DRAFT     ──▶ SCHEDULED ──▶ ACTIVE ──▶ COMPLETED (terminal)
  │               │            │
  ├──▶ CANCELLED  ├──▶ CANCELLED
  └──▶ REVOKED    └──▶ REVOKED ──────▶ REVOKED (terminal)
```
- **Manual transitions only**: Server wall-clock time never silently transitions assignments.
- **Edit lock**: Modifications are permitted only in `DRAFT` or `SCHEDULED`. `ACTIVE`, `COMPLETED`, `CANCELLED`, and `REVOKED` assignments are immutable.
- **Revocation**: Allowed from `DRAFT`, `SCHEDULED`, or `ACTIVE`, requiring a sanitized non-empty `reason` (>= 3 chars).

## 4. Validation Rules
- **Centres**: `centre_code` (`[A-Z0-9_-]{2,32}`, uppercase, immutable after creation); structured text sanitized (control chars stripped, whitespace collapsed, `<`/`>` rejected); `contact_email` validated via `email-validator`; `contact_phone` validated and normalized to E.164 via `phonenumbers`. Duplicate `centre_code` (including concurrent inserts) returns `409`.
- **Deactivation**: Rejects with `409` listing non-terminal assignment counts unless `confirm_revoke=true`, which atomically revokes live assignments, appends status history, emits audit events, and deactivates the centre in one transaction.
- **Schedules (DST-Safe)**: `timezone` must be a valid IANA zone (`zoneinfo` + `tzdata`). Timestamps must be timezone-aware, normalized to UTC, with `start_utc > now` at creation/update, `end_utc > start_utc`, `duration_minutes == (end_utc - start_utc) / 60`, and `exam_date == start_utc.astimezone(ZoneInfo(timezone)).date()`.
- **Batch & Paper Binding**: Only papers belonging to the specified Phase 2 `PaperBatch` whose `Job.status == SUCCESS` are eligible. Multi-paper creation is atomic and returns per-paper `422` details (or `404` if unknown) on failure.
- **Zero-Leak Responses**: All Phase 3A-1 APIs expose opaque `public_id`s only—no internal integer IDs, question text, answer keys, or encryption material.

## 5. Admin-Only API Endpoints (`/api/admin`, RBAC `require_admin`)
- **Centres**: `GET /centres`, `POST /centres`, `GET /centres/{public_id}`, `PATCH /centres/{public_id}`, `POST /centres/{public_id}/activate`, `POST /centres/{public_id}/deactivate`.
- **Eligible Pools**: `GET /assignments/eligible-batches`, `GET /assignments/eligible-batches/{batch_public_id}/papers`.
- **Exam Sessions & Assignments**: `GET /exam-sessions`, `POST /exam-sessions`, `GET /exam-sessions/{public_id}`, `PATCH /exam-sessions/{public_id}`, `POST /exam-sessions/{public_id}/assignments`, `GET /assignments`, `GET /assignments/{public_id}`, `PATCH /assignments/{public_id}`, `POST /assignments/{public_id}/transition`, `POST /assignments/{public_id}/cancel`, `POST /assignments/{public_id}/revoke`.

## 6. Hash-Chained Audit Events
Events recorded atomically in the DB transaction (rolling back the operation on audit failure): `CENTRE_CREATED`, `CENTRE_UPDATED`, `CENTRE_ACTIVATED`, `CENTRE_DEACTIVATED`, `EXAM_SESSION_CREATED`, `EXAM_SESSION_UPDATED`, `ASSIGNMENT_CREATED`, `ASSIGNMENT_UPDATED`, `ASSIGNMENT_STATUS_CHANGED`, `ASSIGNMENT_CANCELLED`, `ASSIGNMENT_REVOKED`.
**PII protection**: `contact_email`, `contact_phone`, and `contact_person` values are never logged in `audit_logs.details_json`; updates to those fields log only the changed field name.

## 7. Design Decisions & Known Limitations
- **Same paper across multiple centres**: Allowed across distinct centres by default within a session (unique active constraint is `(exam_session, paper, centre)`). Can be tightened to one-paper-per-centre globally if stricter leak attribution is desired.
- **Phone format**: Requires international `+` E.164 format (`+91...`, `+1...`) so validation is unambiguous across countries.
- **No automated status scheduler**: Status changes are strictly admin-triggered.
- **No delivery packages yet**: Package encryption/export, centre credentials, and unlock workflows belong to Phase 3A-2.
