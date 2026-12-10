"""Shamir's Secret Sharing over the Mersenne prime field GF(2^521 - 1)."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass

# 521-bit Mersenne prime (2^521 - 1), comfortably larger than 256-bit keys.
PRIME_M521 = (1 << 521) - 1
SHARE_PREFIX = "SSS1"


class ShamirError(Exception):
    """Base error for Shamir Secret Sharing operations."""


class InsufficientSharesError(ShamirError):
    """Raised when fewer than threshold distinct shares are supplied."""


class InvalidShareError(ShamirError):
    """Raised when a share string is malformed or mathematically invalid."""


@dataclass(frozen=True)
class ShamirShare:
    index: int
    value: int

    def encode(self) -> str:
        return f"{SHARE_PREFIX}:{self.index}:{self.value:x}"


def parse_share(token: str) -> ShamirShare:
    """Parse a serialized SSS1:<index>:<hex_value> share string."""
    cleaned = token.strip()
    parts = cleaned.split(":")
    if len(parts) != 3 or parts[0] != SHARE_PREFIX:
        raise InvalidShareError("Invalid Shamir share format")
    try:
        index = int(parts[1])
        value = int(parts[2], 16)
    except ValueError as exc:
        raise InvalidShareError("Malformed Shamir share values") from exc

    if index <= 0 or value < 0 or value >= PRIME_M521:
        raise InvalidShareError("Shamir share out of valid field range")
    return ShamirShare(index=index, value=value)


def hash_share_token(token: str) -> str:
    """Return SHA-256 hex digest of a canonical share token for non-plaintext storage."""
    share = parse_share(token)
    return hashlib.sha256(share.encode().encode("utf-8")).hexdigest()


def _eval_polynomial(coeffs: Sequence[int], x: int) -> int:
    acc = 0
    for coeff in reversed(coeffs):
        acc = (acc * x + coeff) % PRIME_M521
    return acc


def split_secret(
    secret: bytes,
    *,
    threshold: int = 3,
    total_shares: int = 5,
) -> list[ShamirShare]:
    """Split a secret byte string into `total_shares` shares requiring `threshold` shares."""
    if not secret or len(secret) > 64:
        raise ValueError("Secret must be between 1 and 64 bytes")
    if threshold < 2 or threshold > total_shares:
        raise ValueError("Threshold must satisfy 2 <= threshold <= total_shares")

    secret_int = int.from_bytes(secret, "big")
    if secret_int >= PRIME_M521:
        raise ValueError("Secret exceeds field modulus")

    coeffs = [secret_int]
    for idx in range(1, threshold):
        coeff = secrets.randbelow(PRIME_M521)
        if idx == threshold - 1 and coeff == 0:
            coeff = 1 + secrets.randbelow(PRIME_M521 - 1)
        coeffs.append(coeff)

    return [
        ShamirShare(index=x, value=_eval_polynomial(coeffs, x))
        for x in range(1, total_shares + 1)
    ]


def reconstruct_secret(
    shares: Sequence[ShamirShare],
    *,
    threshold: int = 3,
    secret_length: int = 32,
) -> bytes:
    """Reconstruct secret bytes from >= `threshold` distinct Shamir shares using Lagrange interpolation."""
    unique_by_x: dict[int, ShamirShare] = {}
    for share in shares:
        if share.index <= 0 or share.value < 0 or share.value >= PRIME_M521:
            raise InvalidShareError("Share contains invalid field coordinates")
        if share.index not in unique_by_x:
            unique_by_x[share.index] = share

    if len(unique_by_x) < threshold:
        raise InsufficientSharesError(
            f"At least {threshold} independent shares are required; received {len(unique_by_x)}"
        )

    selected = list(unique_by_x.values())[:threshold]
    secret_int = 0
    for i, share_i in enumerate(selected):
        num = 1
        den = 1
        for j, share_j in enumerate(selected):
            if i == j:
                continue
            num = (num * (-share_j.index)) % PRIME_M521
            den = (den * (share_i.index - share_j.index)) % PRIME_M521
        lagrange_coeff = (num * pow(den, -1, PRIME_M521)) % PRIME_M521
        secret_int = (secret_int + share_i.value * lagrange_coeff) % PRIME_M521

    try:
        return secret_int.to_bytes(secret_length, "big")
    except OverflowError as exc:
        raise InvalidShareError("Reconstructed secret failed length validation") from exc
