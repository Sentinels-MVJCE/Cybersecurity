# Screenshots & Visual Walkthrough Assets

This directory is reserved for sanitized UI screenshots captured from live local or Render demo deployments of **CYPHER PAPER**.

> **Security Guideline:** Before adding screenshots here, verify that no live JWT cookies, `otpauth://` TOTP provisioning QR codes, Base32 `V1-...` authorization codes, Shamir key shares, or real user credentials appear in any captured frame.

## Recommended Captures (Mapped to Application Routes)

| Filename (Suggested) | Route | View Description |
|---|---|---|
| `01-login-portal.png` | `/login` | Unified Admin / Setter authentication portal |
| `02-setter-dashboard.png` | `/setter` | Setter question bank, status tracking, and Share action |
| `03-admin-dashboard.png` | `/admin` | Admin security alerts, grouped incidents, and active lock summary |
| `04-batch-generator.png` | `/admin/papers` | Phase 2 Batch Paper Generator, fairness spread, and validator status |
| `05-centres-and-packages.png` | `/admin/packages` | Encrypted SEP3B v1.0 package verification & offline readiness |
| `06-secure-release.png` | `/admin/secure-release` | Base32 authorization code + 3-of-5 Shamir RAM unlock workflow |
| `07-candidate-cbt.png` | `/cbt/exam` | Single-question offline CBT terminal with autosave indicator |
| `08-leak-investigation.png` | `/admin/investigations` | Provenance inspector, similarity indicators, and encrypted evidence vault |
| `09-recovery-workflow.png` | `/admin/recovery-cases` | End-to-end replacement approval and v(N+1) paper recovery pipeline |
| `10-audit-chain.png` | `/admin/audit` | Tamper-evident hash-chained audit ledger viewer |
