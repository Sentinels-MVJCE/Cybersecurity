# Setter-Limit Violation Detector (`QP LEAKED (SUSPECTED)`) — Report-Only Design

## 1. Security Model & Report-Only Behaviour

ExamShield enforces a per-setter limit per examination paper (default `6`, or `max_per_setter` on the paper's `GenerationConfig`). When any paper exceeds this limit, the Setter-Limit Violation Detector flags the paper as **`QP LEAKED (SUSPECTED)`** and creates an Admin alert and investigation case.

**Strictly non-blocking (Exam Continues):**
- Detection **never** locks the paper (`Paper.leak_status` stays `NONE`), **never** wipes in-memory decrypted release handles, **never** revokes SEP3B packages or Phase 3C releases, and **never** blocks or interrupts candidate CBT question delivery, autosave, or final submission (`200 OK`, no `423`).
- Detection executes inside post-commit hooks (`detect_violations_for_paper_safe`) in an isolated DB session. If the detector throws an error, it catches and logs `"VIOLATION_DETECTOR_FAILED"` as an Admin security alert and **never** rolls back or delays the triggering operation.
- An Admin may still optionally escalate using the existing manual `"Lock paper"` control — escalation is never automatic.

## 2. Where Detection Runs

1. **Direct Setter Limit Count (`DIRECT_SETTER_LIMIT`)**: counts distinct questions per effective setter (`COALESCE(Question.author_user_id, Question.setter_id)`) on each paper. Triggers whenever `count > limit`.
2. **Indirect Admin-Proxy Signal (`SETTER_LIMIT_SUSPECTED_PROXY`)**: evaluates questions on the paper added with `created_via = ADMIN_STEPUP` whose `source_ip` or `device_fingerprint` matches a `SETTER` role `UserSession` within `ANOMALY_SETTER_LOOKBACK_DAYS` (reusing `MATCHES_SETTER_SESSION` attribution logic). Reported separately so proxy additions are visible even when attributed to an Admin account.
3. **Hook Trigger Points**:
   - Paper generation final persist (`PAPER_GENERATION` in Phase 1 and Phase 2 batches)
   - Question insert & setter edit (`QUESTION_INSERT`, `QUESTION_EDIT`)
   - Admin step-up paper edits (`ADMIN_STEPUP_INSERT`, `ADMIN_STEPUP_EDIT`, `ADMIN_STEPUP_DELETE`)
   - Replacement approval (`REPLACEMENT_APPROVAL`)
   - Paper regeneration (`PAPER_REGENERATION`)
   - Package creation (`PACKAGE_CREATION`)
   - Offline release readiness (`RELEASE_READINESS`)
   - Scheduled periodic background re-scan of all non-completed papers (`VIOLATION_SCAN_INTERVAL_SECONDS`, default `300s`, plus manual `POST /api/admin/violations/scan`), catching out-of-band DB changes or imports.

## 3. Admin-Credential Attribution Limitation (Honest Threat Boundary)

Questions added via Admin step-up using a compromised or shared Admin credential are recorded with `author_user_id = admin.id`, so a raw per-setter count attributed to `author_user_id` alone cannot distinguish whether an Admin or a colluding/masquerading Setter inserted them. ExamShield covers that gap through **mandatory Admin TOTP + password step-up**, **`MATCHES_SETTER_SESSION` / `NEW_DEVICE_OR_IP` / `CONCURRENT_ADMIN_SESSION` / `BURST` anomaly heuristics**, and **`SETTER_LIMIT_SUSPECTED_PROXY`** violation reporting.

## 4. Indicators, False Positives & Audit Trail

- A violation record (`OPEN` per `(paper, setter, paper_version, violation_type)`, idempotently updated on repeat scans) is an **investigative indicator only — not proof of a leak or proof of guilt**.
- **False positives** can occur on shared lab/exam workstations behind NAT (`source_ip` overlap) or intentionally approved Admin edits from shared terminals. Admins review evidence in the linked Task 5 `NEEDS_INVESTIGATION` case and resolve via TOTP step-up protected **`ACKNOWLEDGED`** or **`FALSE_ALARM`** actions with a written reason (`>= 5` chars).
- If subsequent paper regeneration or remediation brings a paper back under `<= limit`, the next scan transitions the open violation to **`CLEARED`**, removes the `"QP LEAKED (SUSPECTED)"` badge, and records `SETTER_LIMIT_VIOLATION_CLEARED`.
- Hash-chained audit events (`SETTER_LIMIT_VIOLATION_DETECTED`, `SETTER_LIMIT_VIOLATION_CLEARED`, `SETTER_LIMIT_VIOLATION_ACKNOWLEDGED`, `SETTER_LIMIT_VIOLATION_FALSE_ALARM`, `VIOLATION_DETECTOR_FAILED`) never log question text, options, keys, TOTP secrets, or shares.

## 5. Preventive Gate Remains Active

Atomic insert-time enforcement (`"Setter X exceeded limit N/M"`) remains unchanged in `stepup_service`. Prevented inserts roll back immediately and emit `SETTER_LIMIT_EXCEEDED` without triggering a leak badge on the paper; this detector acts strictly as the **post-commit safety net**.
