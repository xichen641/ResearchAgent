from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class StoredBlob:
    sha256: str
    relpath: str
    byte_size: int


class BlobStore(Protocol):
    def put_pdf(self, data: bytes) -> StoredBlob: ...
    def resolve_path(self, relpath: str) -> Path: ...
    def exists(self, relpath: str) -> bool: ...
    def read_range(self, relpath: str, start: int, end: int) -> bytes: ...
    def page_image_cache_path(self, sha256: str, page: int, dpi: int = 150) -> Path: ...


class LocalBlobStore:
    """Content-addressed local filesystem blob store (`blobs/sha256/<ab>/<hash>.pdf`).

    Invariants:
    - Immutable SHA-256 addressing prevents partial overwrites and preserves historical citations.
    - Path traversal is blocked on every lookup.
    """

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.blobs_dir = self.root_dir / "blobs" / "sha256"
        self.cache_dir = self.root_dir / "cache" / "page-images"
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def put_pdf(self, data: bytes) -> StoredBlob:
        if not data:
            raise ValueError("Empty PDF upload is not allowed")
        digest = hashlib.sha256(data).hexdigest()
        prefix = digest[:2]
        relpath = f"blobs/sha256/{prefix}/{digest}.pdf"
        target = self.root_dir / relpath
        target.parent.mkdir(parents=True, exist_ok=True)

        if not target.exists():
            fd, tmp_name = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=str(target.parent))
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, target)
            except BaseException:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise

        return StoredBlob(sha256=digest, relpath=relpath, byte_size=len(data))

    def resolve_path(self, relpath: str) -> Path:
        candidate = (self.root_dir / relpath).resolve()
        if not candidate.is_relative_to(self.root_dir):
            raise ValueError("Invalid blob relative path")
        return candidate

    def exists(self, relpath: str) -> bool:
        return self.resolve_path(relpath).is_file()

    def read_range(self, relpath: str, start: int, end: int) -> bytes:
        path = self.resolve_path(relpath)
        if not path.is_file():
            raise FileNotFoundError(relpath)
        size = path.stat().st_size
        if start < 0 or end < start or start >= size:
            raise ValueError("Invalid byte range")
        clamped_end = min(end, size - 1)
        length = clamped_end - start + 1
        with path.open("rb") as handle:
            handle.seek(start)
            return handle.read(length)

    def page_image_cache_path(self, sha256: str, page: int, dpi: int = 150) -> Path:
        safe_hash = sha256.lower()
        if len(safe_hash) != 64 or any(c not in "0123456789abcdef" for c in safe_hash):
            raise ValueError("Invalid sha256")
        folder = self.cache_dir / safe_hash[:2] / safe_hash
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"p{page:04d}_{dpi}dpi.png"
