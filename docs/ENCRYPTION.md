# Cryptography, Envelope Encryption & Key Custody — CYPHER PAPER

This document details all cryptographic algorithms, container specifications, key custody ceremonies, and in-memory release guarantees implemented under `backend/app/security/`. For binary layout offsets of `.sep3b`, see also [phase3b-package-format.md](phase3b-package-format.md).

---

## 1. Cryptographic Inventory

| Primitive / Mechanism | Library / Module | Purpose in CYPHER PAPER |
|---|---|---|
| **AES-256-GCM** | `cryptography` (`AESGCM`) via `envelope.py` | Payload encryption for Phase 1 distributions, `SEP3B` v1.0 exam packages, `AnswerKeyPackage` payloads, `EncryptedAnswerBackup`, `SyncBundle` transfers, investigation evidence files/text, and Admin TOTP secrets at rest. |
| **X25519 + HKDF-SHA256** | `cryptography` via `envelope.py` | Ephemeral ECDH key agreement + HKDF-SHA256 key derivation (`salt=None`, domain `info`) wrapping per-package 256-bit DEKs for the system master X25519 public key. |
| **Ed25519** | `cryptography` via `signing.py` | Digital signatures over deterministic canonical JSON manifests inside `SEP3B` v1.0 packages and post-exam `SyncBundle` exports. Public keys stored in `signing_keys`; signing private seed stays strictly in environment config (`PACKAGE_SIGNING_PRIVATE_KEY_B64`). |
| **Shamir Secret Sharing** | Custom `shamir.py` over `GF(2^521 - 1)` | 3-of-5 threshold splitting (`SSS1:<index>:<hex>`) of the 32-byte X25519 master private key across 5 `KeyCustodian` slots bound to `ADMIN` accounts. |
| **SHA-256** | Python `hashlib` | Canonical paper manifests, normalized question fingerprints (`NFKC`), `audit_logs` hash chains, chunk hashes, file integrity verification, and public key fingerprints. |
| **HMAC-SHA256** | Python `hmac` / `CENTRE_AUTH_HMAC_KEY` | Verifiers for Base32 centre auth codes (`auth_code.py`), Admin step-up edit tokens, CBT session cookies, and `CentreDevice` terminal tokens. |
| **Argon2id & RFC 6238 TOTP** | `argon2-cffi`, `totp.py` | Password hashing, candidate seat passcodes, one-time Admin recovery codes, and 6-digit / 30s HMAC-SHA1 step-up verification. |

---

## 2. Envelope Encryption & `SEP3B` Distribution Workflow

```mermaid
flowchart LR
    ApprovedPaper["Approved Paper Content (Correct Options Stripped)"] --> RandomDEK["Generate Random 256-bit DEK (Fresh Per Version)"]
    RandomDEK --> AESGCM["AES-256-GCM Encrypt + 8-Field AAD Context"]
    AESGCM --> Ciphertext["Ciphertext + 96-bit Nonce + Chunk SHA-256 Hashes"]
    RandomDEK --> WrapDEK["X25519 Ephemeral Key + Master Public Key -> HKDF-SHA256 -> AES-GCM Wrap DEK (with same AAD)"]
    Ciphertext --> Manifest["Canonical Deterministic JSON Manifest"]
    WrapDEK --> Manifest
    Manifest --> Ed25519Sign["Ed25519 Sign Manifest Bytes (PACKAGE_SIGNING_PRIVATE_KEY_B64)"]
    Ed25519Sign --> SEP3B["SEP3B v1.0 Binary Package (Central Store)"]
    SEP3B --> RangeDL["Resumable HTTP Range + ETag Transfer"]
    RangeDL --> CentreStore["Centre Store (PACKAGE_CENTRE_DIR/<centre_id>/)"]
    CentreStore --> VerifyPkg["Offline/Online Verifier: Ed25519 Sig + SHA-256 + AAD Consistency -> READY_FOR_OFFLINE_EXAM"]
```

### Mandatory 8-Field AAD Context Binding

Both the AES-256-GCM paper ciphertext and the X25519-wrapped DEK authenticate canonical UTF-8 JSON containing:

- `assignment_id`
- `centre_id`
- `format_version` (`"1.0"`)
- `package_id`
- `package_version`
- `paper_batch_id`
- `paper_id`
- `session_id`

Moving a `.sep3b` file or wrapped-key block to any other centre, session, assignment, or version fails GCM tag authentication immediately.

---

## 3. Threshold Key Custody & Shamir 3-of-5 Recovery (`GF(2^521 - 1)`)

The X25519 master private key is split during ceremony setup (`initialize_master_key_ceremony`):

- Shares use format `SSS1:<index>:<hex>` with Mersenne prime field `P = 2^521 - 1` (`shamir.py`).
- **No Plaintext Master Key on Disk:** SQLite stores only `public_key_b64`, `master_key_sha256`, `threshold=3`, `total_shares=5`, and custodian mappings (`KeyCustodian.share_index` + `share_fingerprint_sha256`).
- **Share Storage During Seeding:** `seed.py` / `demo_seed.py` output shares into gitignored `.custodian_shares.json` for local/demo custodians to distribute securely out-of-band. Plaintext shares are never persisted in SQLite or logs.

```mermaid
sequenceDiagram
    participant Admin as Admin / Centre Coordinator
    participant API as FastAPI Release Controller
    participant RAM as Process In-Memory Vault
    participant C1 as Custodian 1 (ADMIN)
    participant C2 as Custodian 2 (ADMIN)
    participant C3 as Custodian 3 (ADMIN)

    Admin->>API: POST /api/admin/releases/validate-code (Base32 V1-... Code)
    API->>API: Constant-time HMAC verifier + checksum + binding + expiry check
    API-->>Admin: Release CODE_VERIFIED / Ready for shares
    C1->>API: Authenticate + Submit Share 1 (/shares)
    API->>RAM: Store share bytes in RAM slot 1
    C2->>API: Authenticate + Submit Share 2 (/shares)
    API->>RAM: Store share bytes in RAM slot 2
    C3->>API: Authenticate + Submit Share 3 (/shares)
    API->>RAM: Threshold 3/5 reached -> READY_TO_UNLOCK
    Admin->>API: POST /api/admin/releases/{id}/unlock
    API->>API: Verify SEP3B Ed25519 signature, SHA-256 & AAD
    API->>RAM: Reconstruct X25519 Master Key in bytearray -> Unwrap DEK -> Decrypt Paper
    API->>RAM: Zeroize master key & DEK bytearrays in finally; cache paper in TTL RAM handle
    API-->>Admin: Status DECRYPTED (Candidate CBT Delivery Unlocked)
```

---

## 4. In-Memory Decryption, TTL, Zeroization & Crash Recovery

- **Process RAM Isolation (`release_memory.py`):** Decrypted paper questions remain strictly in memory indexed by `release_public_id` with explicit expiration (`expires_at`). Neither decrypted papers nor unwrapped DEKs are written back to disk.
- **Bytearray Zeroization:** Cryptographic modules unwrap DEKs and reconstruct master private keys into mutable `bytearray` buffers scrubbed with `0x00` in `finally` blocks immediately after decryption.
- **Leak & Crash Clearing:** Triggering a leak lock (`LEAK_LOCKED`) or shutting down the process (`lifespan` exit) invokes `wipe_all_in_memory_release_state()` or targeted handle erasure. Unclean restarts invoke `recover_interrupted_releases()` at startup, marking active releases `FAILED` (`INTERRUPTED`) cleanly so Admins can run explicit `/rearm` with fresh authorization codes and 3-of-5 shares.
