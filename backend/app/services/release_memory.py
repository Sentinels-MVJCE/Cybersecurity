"""Single-process strictly in-memory Shamir share vault and decrypted-paper handle store.

Zero persistence guarantees:
- Shares and decrypted plaintext payloads live ONLY in process memory (`bytearray`s).
- Neither DB tables, disk files, temp directories, logs, nor API responses ever store them.
- Wiping zeros mutable `bytearray` buffers immediately on completion, failure, revocation,
  TTL expiry, or FastAPI shutdown. (Runtime limitation: CPython immutable objects parsed
  from JSON and allocator arenas cannot be cryptographically purged by user-space Python.)
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field


def _wipe_bytearray(buf: bytearray | None) -> None:
    if buf is not None:
        for idx in range(len(buf)):
            buf[idx] = 0


@dataclass
class ShareSessionBuffer:
    release_public_id: str
    assignment_public_id: str
    expires_monotonic: float
    # Maps share_index -> mutable bytearray of encoded SSS1 share token
    shares_by_index: dict[int, bytearray] = field(default_factory=dict)
    # Maps custodian_user_id -> share_index
    custodians_by_user: dict[int, int] = field(default_factory=dict)

    def wipe(self) -> None:
        for buf in self.shares_by_index.values():
            _wipe_bytearray(buf)
        self.shares_by_index.clear()
        self.custodians_by_user.clear()


class InMemoryShareVault:
    """Thread-safe in-memory custodian share collector with monotonic TTL enforcement."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ShareSessionBuffer] = {}

    def create_or_reset(
        self,
        *,
        release_public_id: str,
        assignment_public_id: str,
        ttl_seconds: int,
    ) -> float:
        expires = time.monotonic() + max(1, ttl_seconds)
        with self._lock:
            existing = self._sessions.pop(release_public_id, None)
            if existing is not None:
                existing.wipe()
            self._sessions[release_public_id] = ShareSessionBuffer(
                release_public_id=release_public_id,
                assignment_public_id=assignment_public_id,
                expires_monotonic=expires,
            )
        return expires

    def is_active_and_unexpired(self, release_public_id: str) -> bool:
        with self._lock:
            buf = self._sessions.get(release_public_id)
            if buf is None:
                return False
            if time.monotonic() > buf.expires_monotonic:
                buf.wipe()
                self._sessions.pop(release_public_id, None)
                return False
            return True

    def add_share(
        self,
        *,
        release_public_id: str,
        assignment_public_id: str,
        custodian_user_id: int,
        share_index: int,
        share_token: str,
        ttl_seconds: int,
    ) -> int:
        now_m = time.monotonic()
        with self._lock:
            session = self._sessions.get(release_public_id)
            if session is None:
                session = ShareSessionBuffer(
                    release_public_id=release_public_id,
                    assignment_public_id=assignment_public_id,
                    expires_monotonic=now_m + max(1, ttl_seconds),
                )
                self._sessions[release_public_id] = session
            elif now_m > session.expires_monotonic:
                session.wipe()
                self._sessions.pop(release_public_id, None)
                raise TimeoutError("In-memory custodian share session expired")

            if session.assignment_public_id != assignment_public_id:
                raise ValueError("Share session assignment binding mismatch")
            if custodian_user_id in session.custodians_by_user:
                raise ValueError("Custodian already submitted a share in memory")
            if share_index in session.shares_by_index:
                raise ValueError("Duplicate share index in memory")

            session.shares_by_index[share_index] = bytearray(share_token.strip().encode("utf-8"))
            session.custodians_by_user[custodian_user_id] = share_index
            return len(session.shares_by_index)

    def count_shares(self, release_public_id: str) -> int:
        with self._lock:
            session = self._sessions.get(release_public_id)
            if session is None:
                return 0
            if time.monotonic() > session.expires_monotonic:
                session.wipe()
                self._sessions.pop(release_public_id, None)
                return 0
            return len(session.shares_by_index)

    def read_shares_copy(self, release_public_id: str) -> list[tuple[int, str]]:
        """Return temporary tuples (custodian_share_index, decoded_token) if unexpired."""
        with self._lock:
            session = self._sessions.get(release_public_id)
            if session is None:
                raise KeyError("No active in-memory share session")
            if time.monotonic() > session.expires_monotonic:
                session.wipe()
                self._sessions.pop(release_public_id, None)
                raise TimeoutError("In-memory custodian share session expired")
            return [
                (idx, bytes(buf).decode("utf-8"))
                for idx, buf in sorted(session.shares_by_index.items())
            ]

    def wipe_session(self, release_public_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(release_public_id, None)
            if session is not None:
                session.wipe()

    def wipe_all(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                session.wipe()
            self._sessions.clear()


@dataclass
class ReleasedPaperHandle:
    """Internal server-only handle for decrypted exam paper content consumed by Phase 3D."""

    release_public_id: str
    assignment_public_id: str
    centre_public_id: str
    package_public_id: str
    package_version: int
    paper_public_id: str
    question_count: int
    created_monotonic: float
    expires_monotonic: float
    _payload_buf: bytearray
    wiped: bool = False

    def is_usable(self) -> bool:
        return (not self.wiped) and (time.monotonic() <= self.expires_monotonic)

    def read_payload_dict(self) -> dict[str, object]:
        """Internal Phase 3D access point only; never invoke inside Phase 3C HTTP handlers."""
        if self.wiped:
            raise RuntimeError("Released paper handle has been wiped")
        if time.monotonic() > self.expires_monotonic:
            self.wipe()
            raise TimeoutError("Released paper handle TTL has expired")
        return json.loads(bytes(self._payload_buf).decode("utf-8"))

    def wipe(self) -> None:
        _wipe_bytearray(self._payload_buf)
        self.wiped = True


class InMemoryReleasedPaperStore:
    """Process-local TTL store holding decrypted examination paper handles."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handles: dict[str, ReleasedPaperHandle] = {}

    def put_handle(
        self,
        *,
        release_public_id: str,
        assignment_public_id: str,
        centre_public_id: str,
        package_public_id: str,
        package_version: int,
        paper_public_id: str,
        question_count: int,
        payload_buffer: bytearray,
        ttl_seconds: int,
    ) -> ReleasedPaperHandle:
        now_m = time.monotonic()
        handle = ReleasedPaperHandle(
            release_public_id=release_public_id,
            assignment_public_id=assignment_public_id,
            centre_public_id=centre_public_id,
            package_public_id=package_public_id,
            package_version=package_version,
            paper_public_id=paper_public_id,
            question_count=question_count,
            created_monotonic=now_m,
            expires_monotonic=now_m + max(1, ttl_seconds),
            _payload_buf=payload_buffer,
        )
        with self._lock:
            old = self._handles.pop(release_public_id, None)
            if old is not None:
                old.wipe()
            self._handles[release_public_id] = handle
        return handle

    def get_handle(self, release_public_id: str) -> ReleasedPaperHandle | None:
        """Internal interface for future Phase 3D offline CBT engine."""
        with self._lock:
            handle = self._handles.get(release_public_id)
            if handle is None:
                return None
            if not handle.is_usable():
                handle.wipe()
                self._handles.pop(release_public_id, None)
                return None
            return handle

    def get_handle_by_assignment(self, assignment_public_id: str) -> ReleasedPaperHandle | None:
        with self._lock:
            for rel_id, handle in list(self._handles.items()):
                if handle.assignment_public_id == assignment_public_id:
                    if not handle.is_usable():
                        handle.wipe()
                        self._handles.pop(rel_id, None)
                        return None
                    return handle
        return None

    def wipe_release(self, release_public_id: str) -> None:
        with self._lock:
            handle = self._handles.pop(release_public_id, None)
            if handle is not None:
                handle.wipe()

    def wipe_all(self) -> None:
        with self._lock:
            for handle in self._handles.values():
                handle.wipe()
            self._handles.clear()


share_vault = InMemoryShareVault()
released_paper_store = InMemoryReleasedPaperStore()


def wipe_all_in_memory_release_state() -> None:
    """Zero all custodian share buffers and decrypted paper handles in memory."""
    share_vault.wipe_all()
    released_paper_store.wipe_all()
