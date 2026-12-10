# Phase 3B Encrypted Examination Package Format Specification (`SEP3B` v1.0)

## 1. Purpose & Design Goals
`SEP3B` is a deterministic, self-contained, tamper-evident binary container format for distributing encrypted examination papers from the central store to examination centre package stores prior to exam-day key release.

- **Confidentiality:** Each package version is encrypted with a fresh random 256-bit AES-GCM Data Encryption Key (DEK), never reused across packages or versions. Answer keys (`correct_option`), master private keys, Shamir shares, and plaintext DEKs are **never** included.
- **Context Binding (AAD):** Both payload encryption and DEK key wrapping authenticate the full 8-field assignment context (`centre_id`, `session_id`, `assignment_id`, `paper_id`, `paper_batch_id`, `package_id`, `package_version`, `format_version`). Moving ciphertext or wrapped DEKs across centres, sessions, assignments, or versions fails GCM tag verification.
- **Manifest Authentication:** Canonical UTF-8 manifest bytes are signed with **Ed25519**. SHA-256 hashes provide integrity checking; authenticity comes from the Ed25519 signature and AES-256-GCM authentication tags.
- **Offline Verifiability:** An offline verifier can validate completeness, container structure, `content_sha256`, `ciphertext_chunk_hashes`, `manifest_sha256`, Ed25519 signature, AAD consistency, and trusted assignment metadata using only the `.sep3b` file and the trusted signing public key—without possessing any decryption key or database access.

---

## 2. Binary Container Layout (`SEP3B` v1.0)

All multi-byte integers are unsigned **big-endian** (`>`):

| Offset | Size (bytes) | Field | Description |
|---|---:|---|---|
| `0` | `5` | `magic` | ASCII literal `SEP3B` |
| `5` | `1` | `format_major` | `1` |
| `6` | `1` | `format_minor` | `0` (combined `"1.0"`) |
| `7` | `4` | `manifest_len` | Byte length of canonical UTF-8 `manifest_json` |
| `11` | `4` | `signature_len` | Byte length of raw Ed25519 signature (`64`) |
| `15` | `4` | `wrapped_key_block_len` | Byte length of canonical UTF-8 `wrapped_key_block_json` |
| `19` | `4` | `payload_nonce_len` | Byte length of AES-256-GCM payload nonce (`12`) |
| `23` | `8` | `ciphertext_len` | Byte length of AES-256-GCM ciphertext + 16-byte tag |
| `31` | `manifest_len` | `manifest_bytes` | Canonical JSON manifest (UTF-8) |
| `31 + m` | `signature_len` | `signature_bytes` | Raw 64-byte Ed25519 signature over `manifest_bytes` |
| `+ s` | `wrapped_key_block_len` | `wrapped_key_block_bytes` | Canonical JSON wrapped-key metadata |
| `+ w` | `payload_nonce_len` | `payload_nonce_bytes` | 96-bit random AES-GCM nonce |
| `+ n` | `ciphertext_len` | `ciphertext_bytes` | AES-256-GCM encrypted answer-key-free delivery payload |

Total file size MUST exactly equal `31 + manifest_len + signature_len + wrapped_key_block_len + payload_nonce_len + ciphertext_len`, and MUST NOT exceed `PACKAGE_MAX_BYTES` (default **50 MiB = `52,428,800` bytes**).

---

## 3. Canonicalisation & Manifest Schema

Every JSON block (`manifest_bytes`, `wrapped_key_block_bytes`, and AAD JSON) uses deterministic serialization:
- `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")`

### Signed Manifest Fields
- `format_version`: `"1.0"`
- `package_id`: opaque UUID4 public ID
- `package_version`: positive integer (`1, 2, ...`)
- `centre_id`, `centre_code`: opaque centre UUID4 and uppercase centre code
- `session_id`, `exam_date`, `start_utc`, `end_utc`, `timezone`, `duration_minutes`: session schedule metadata
- `assignment_id`: opaque assignment UUID4
- `paper_id`, `paper_index`, `paper_batch_id`: opaque Phase 2 paper & batch references
- `source_paper_content_hash`: Phase 3A `paper_content_hash_snapshot`
- `source_manifest_hash`: Phase 3A `manifest_hash_snapshot`
- `content_sha256`: lowercase hex SHA-256 of `ciphertext_bytes`
- `ciphertext_size_bytes`: byte length of `ciphertext_bytes`
- `chunk_size`: chunk size in bytes (default `65536`, 64 KiB)
- `ciphertext_chunk_hashes`: ordered array of SHA-256 hex digests for each `chunk_size` slice of `ciphertext_bytes`
- `encryption_algorithm`: `"AES-256-GCM"`
- `key_wrap_algorithm`: `"X25519-HKDF-SHA256-AES256GCM"`
- `signing_algorithm`: `"Ed25519"`
- `signing_key_id`: ID of the signing key used to produce `signature_bytes`
- `recipient_key_ref`: reference to the recipient wrapping public key (`system-master-x25519-<prefix>`)
- `wrapped_key_ref`: SHA-256 reference of the `wrapped_key_block_bytes`
- `created_at`: UTC ISO-8601 timestamp with `"Z"` suffix and seconds precision

### Wrapped-Key Block Fields (Unencrypted Header Block)
- `algorithm`: `"X25519-HKDF-SHA256-AES256GCM"`
- `recipient_key_ref`: matches signed manifest `recipient_key_ref`
- `ephemeral_pub_b64`: ephemeral X25519 public key (base64, 32 bytes)
- `wrap_nonce_b64`: 12-byte GCM nonce (base64)
- `wrapped_dek_b64`: AES-256-GCM wrapped 256-bit DEK (base64)
- `aad_context`: canonical object containing `{assignment_id, centre_id, format_version, package_id, package_version, paper_batch_id, paper_id, session_id}`

> **Security invariant:** No plaintext DEK, master private key, Shamir share, signing private key, or question `correct_option` is ever written to the container.

---

## 4. Signing Key Custody & Rotation
- Signing private keys (`Ed25519`, 32-byte raw seed base64) are loaded exclusively from environment configuration (`PACKAGE_SIGNING_PRIVATE_KEY_B64` and `PACKAGE_SIGNING_KEY_ID`) and are never persisted to SQLite, logs, or package files.
- Public keys are registered in the `signing_keys` table indexed by `key_id` with `is_active` and `retired_at` timestamps so older verified packages can still be validated after key rotation.
- Offline verifiers receive a pinned trusted public key bundle (`{key_id -> public_key_b64}`) out-of-band / via trusted centre provisioning media, never trusting unauthenticated keys inside the package itself.

---

## 5. Chunking & Resumable Download Model
- **Central Store vs. Centre Store:** Packages are generated atomically into the central package store (`PACKAGE_CENTRAL_DIR`). "Download" copies the encrypted `.sep3b` container into an isolated per-centre store (`PACKAGE_CENTRE_DIR/<centre_public_id>/`), initiated by an `ADMIN`.
- **Resumable Protocol:** Downloads stream chunks over HTTP `Range: bytes=<offset>-<end>` paired with `ETag` (the full container `file_sha256`) and `If-Range`. Each received chunk is verified against the package's stored `container_chunk_hashes` before advancing the persisted byte offset in `package_downloads`.
- **Atomic Promotion:** Bytes are written to a `.part` temporary file in the centre store and promoted via atomic rename (`os.replace`) only after `bytes_downloaded == size_bytes` and full container `file_sha256` matches. Interrupted or corrupted downloads remain `INCOMPLETE` or `FAILED`.
- **Download != Verified:** Completing a download only confirms file transfer; an explicit verification run (`ONLINE` or standalone offline verifier) is required to confirm signature and package binding.
