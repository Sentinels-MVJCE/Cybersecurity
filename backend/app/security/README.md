# Security Module

Implements cryptographic custody, envelope encryption, and tamper-evident audit logging:

- `shamir.py`: Shamir's Secret Sharing over `GF(2^521 - 1)` supporting 3-of-5 key share splitting and Lagrange interpolation reconstruction.
- `envelope.py`: AES-256-GCM payload encryption with per-paper Data Encryption Keys (DEKs) wrapped via X25519 ECDH + HKDF-SHA256, plus per-centre SHA-256 watermarks.
- `audit.py`: Hash-chained append-only audit log recording key authorization, share submission, reconstruction, distribution, and administrative events.
