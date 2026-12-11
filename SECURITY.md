# Security Policy

**CYPHER PAPER** is designed around data-centric security, explicit threat boundaries, defense in depth, and forensic accountability. For a detailed technical breakdown of implemented controls, cryptographic primitives, and documented operational limitations, refer to [docs/SECURITY.md](docs/SECURITY.md) and [docs/ENCRYPTION.md](docs/ENCRYPTION.md).

---

## Reporting a Vulnerability

If you discover a security vulnerability in **CYPHER PAPER**, please report it responsibly rather than disclosing it publicly in an issue or pull request.

### How to Report

1. Open a **private security advisory** on the GitHub repository (`Security` tab -> `Advisories` -> `Report a vulnerability`) at:  
   `https://github.com/Sentinels-MVJCE/Cybersecurity/security/advisories/new`
2. Alternatively, contact Team **SENTINELS** through the repository maintainers' GitHub profiles (`Sentinels-MVJCE`).

### Information to Include

- Affected component, endpoint, file path, or workflow stage (e.g., Auth/RBAC, SEP3B packaging, Phase 3C Shamir release, CBT delivery, Step-Up TOTP, Investigation/Quarantine).
- Clear reproduction steps or proof-of-concept scenario.
- Security impact assessment (confidentiality, integrity, privilege escalation, key custody bypass, or availability).
- Suggested remediation or hardening approach, if known.

### Disclosure Expectations

- **Never** attach real environment files (`.env`), `.custodian_shares.json`, private keys, TOTP secrets, or SQLite databases (`*.db`) to any report.
- Please allow time for reproduction, validation, and remediation before publishing technical details.

---

## Supported Architecture Scope & Honest Boundaries

When evaluating security findings against CYPHER PAPER, distinguish **implemented cryptographic/server controls** from **documented environment boundaries**:

- **In Scope:** Authentication, Argon2id/JWT/cookie security, RBAC enforcement, Shamir 3-of-5 key reconstruction, AES-256-GCM / X25519 / Ed25519 package & sync integrity, Admin TOTP Step-Up binding, in-memory key/paper isolation, hash-chained audit logs, quarantine transitions, and SQLite transactional safety.
- **Documented Out-of-Scope / Environmental Threats:**
  - Physical camera capture, printed leaks, verbal disclosure, or compromised unmanaged candidate browser/OS environments.
  - Physical cold-boot or root memory forensics on host RAM (Python immutable `bytes` cannot guarantee hardware memory zeroization, though sensitive secrets use mutable `bytearray` wiping in `finally` blocks).
  - Offline local OS clock tampering during air-gapped centre sessions without hardware attestation.
  - Collusion of >= 3 out of 5 Key Custodians (threshold design assumes < 3 compromised shares).
