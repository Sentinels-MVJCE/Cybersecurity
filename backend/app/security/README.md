# Security Module Stub (Reserved for Phases 5–8)

This directory is intentionally empty in **Phase 1**.

## Planned Modules (Future Phases)

- **Phase 5 — Envelope Encryption & Threshold Cryptography**:
  - AES-256-GCM content encryption for examination papers and question payloads
  - Envelope encryption wrapping Data Encryption Keys (DEKs)
  - Shamir's Secret Sharing (3-of-5 threshold key split) for Master Key / KEK custody

- **Phase 6 — Trustee Authorisation & Secure Distribution**:
  - Multi-trustee quorum verification before key reconstruction
  - Scheduled release gates and per-centre encrypted package distribution

- **Phase 7 — Digital Watermarking & Leak Detection**:
  - Invisible per-centre / per-copy watermarking embedded during distribution
  - Leak attribution and forensic extraction utilities

- **Phase 8 — Tamper-Evident Audit Logging & Monitoring**:
  - Hash-chained, append-only audit log entries
  - Integrity verification and anomaly detection hooks
