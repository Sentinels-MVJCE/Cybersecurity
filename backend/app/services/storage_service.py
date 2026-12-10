"""Filesystem storage abstraction for central and per-centre encrypted exam package stores."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings


class StorageError(Exception):
    """Raised when package storage paths, reads, writes, or space checks fail."""


@dataclass(frozen=True)
class StoredObjectInfo:
    relative_path: str
    absolute_path: Path
    size_bytes: int
    file_sha256: str
    container_chunk_hashes: list[str]


class LocalPackageStore:
    """Safe path-confined filesystem store supporting atomic writes and range reads."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve_safe(self, relative_path: str) -> Path:
        """Resolve a relative path safely within the store root, blocking path traversal."""
        cleaned = relative_path.strip().lstrip("/\\")
        if not cleaned or ".." in Path(cleaned).parts:
            raise StorageError("Invalid storage relative path")
        target = (self.root / cleaned).resolve()
        if target != self.root and not target.is_relative_to(self.root):
            raise StorageError("Path escapes storage root")
        return target

    def write_atomic(
        self,
        *,
        relative_path: str,
        data: bytes,
        chunk_size: int,
    ) -> StoredObjectInfo:
        """Write package bytes via a staging .part file and atomically replace target."""
        target = self.resolve_safe(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target.parent / f".tmp-{target.name}-{uuid.uuid4().hex}"
        try:
            with temp_path.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_path, target)
        except Exception as exc:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
            raise StorageError(f"Failed atomic package write: {exc}") from exc

        file_sha256 = hashlib.sha256(data).hexdigest()
        chunk_hashes = compute_chunk_hashes(data, chunk_size)
        return StoredObjectInfo(
            relative_path=Path(relative_path).as_posix(),
            absolute_path=target,
            size_bytes=len(data),
            file_sha256=file_sha256,
            container_chunk_hashes=chunk_hashes,
        )

    def read_range(self, relative_path: str, *, start: int, end_inclusive: int) -> bytes:
        """Read an inclusive byte range [start, end_inclusive] from an existing file."""
        target = self.resolve_safe(relative_path)
        if not target.is_file():
            raise StorageError("Stored package file does not exist")
        file_size = target.stat().st_size
        if start < 0 or end_inclusive < start or end_inclusive >= file_size:
            raise StorageError("Requested byte range out of bounds")
        length = end_inclusive - start + 1
        with target.open("rb") as fh:
            fh.seek(start)
            return fh.read(length)

    def read_all(self, relative_path: str) -> bytes:
        target = self.resolve_safe(relative_path)
        if not target.is_file():
            raise StorageError("Stored package file does not exist")
        return target.read_bytes()

    def exists(self, relative_path: str) -> bool:
        try:
            return self.resolve_safe(relative_path).is_file()
        except StorageError:
            return False

    def file_size(self, relative_path: str) -> int:
        target = self.resolve_safe(relative_path)
        if not target.is_file():
            raise StorageError("Stored package file does not exist")
        return int(target.stat().st_size)

    def free_bytes(self) -> int:
        usage = shutil.disk_usage(self.root)
        return int(usage.free)


def compute_chunk_hashes(data: bytes, chunk_size: int) -> list[str]:
    """Compute ordered SHA-256 hex digests for fixed-size chunks of `data`."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not data:
        return []
    return [
        hashlib.sha256(data[offset : offset + chunk_size]).hexdigest()
        for offset in range(0, len(data), chunk_size)
    ]


def get_central_store(settings: Settings) -> LocalPackageStore:
    return LocalPackageStore(settings.package_central_dir)


def get_centre_store(settings: Settings) -> LocalPackageStore:
    return LocalPackageStore(settings.package_centre_dir)


def get_backup_store(settings: Settings) -> LocalPackageStore:
    return LocalPackageStore(settings.backup_storage_dir)


def get_sync_store(settings: Settings) -> LocalPackageStore:
    return LocalPackageStore(settings.sync_export_dir)
