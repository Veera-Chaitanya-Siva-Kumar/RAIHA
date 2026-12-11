import hashlib
import os
import tempfile
from pathlib import Path
from typing import Protocol


class StorageError(Exception):
    """Raised when reading, writing, or deleting stored files fails."""


class StorageBackend(Protocol):
    """Abstraction allowing local filesystem storage now and S3-compatible backends later."""

    def save_bytes(self, storage_key: str, data: bytes) -> str:
        """Persist raw bytes under storage_key and return the normalized storage key."""
        ...

    def save_bytes_atomic(self, storage_key: str, data: bytes) -> str:
        """Atomically persist bytes via temporary sibling file and os.replace()."""
        ...

    def verify_sha256(self, storage_key: str, expected_sha256: str) -> bool:
        """Return True iff storage_key exists as a file and matches expected SHA-256."""
        ...

    def read_bytes_bounded(self, storage_key: str, max_bytes: int) -> bytes:
        """Safely read at most max_bytes from a validated storage object."""
        ...

    def open_path(self, storage_key: str) -> Path:
        """Resolve a safe readable path for streaming downloads."""
        ...

    def delete(self, storage_key: str) -> None:
        """Delete an object if it exists."""
        ...


class LocalStorageBackend:
    """Local disk storage strictly confined outside public static directories."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def safe_resolve(self, storage_key: str) -> Path:
        return self._safe_resolve(storage_key)

    def _safe_resolve(self, storage_key: str) -> Path:
        if not storage_key or "\x00" in storage_key:
            raise StorageError("Invalid storage key.")
        normalized = storage_key.lstrip("/\\")
        candidate = (self.root_dir / normalized).resolve()
        if not candidate.is_relative_to(self.root_dir):
            raise StorageError("Path traversal attempt blocked.")
        return candidate

    def save_bytes(self, storage_key: str, data: bytes) -> str:
        target = self._safe_resolve(storage_key)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(data)
        except OSError as exc:
            raise StorageError("Failed to write file to local storage.") from exc
        return target.relative_to(self.root_dir).as_posix()

    def save_bytes_atomic(self, storage_key: str, data: bytes) -> str:
        target = self._safe_resolve(storage_key)
        tmp_path: Path | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=target.parent,
                prefix=".tmp_",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
        except OSError as exc:
            raise StorageError("Failed to atomically write file to local storage.") from exc
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return target.relative_to(self.root_dir).as_posix()

    def verify_sha256(self, storage_key: str, expected_sha256: str) -> bool:
        try:
            target = self._safe_resolve(storage_key)
            if not target.is_file():
                return False
            digest = hashlib.sha256()
            with open(target, "rb") as handle:
                for chunk in iter(lambda: handle.read(65_536), b""):
                    digest.update(chunk)
            return digest.hexdigest() == expected_sha256
        except (StorageError, OSError):
            return False

    def open_path(self, storage_key: str) -> Path:
        target = self._safe_resolve(storage_key)
        if not target.is_file():
            raise StorageError("Stored file could not be located.")
        return target

    def read_bytes_bounded(self, storage_key: str, max_bytes: int) -> bytes:
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
            raise StorageError("max_bytes must be a positive integer.")
        target = self._safe_resolve(storage_key)
        if not target.is_file():
            raise StorageError("Stored file could not be located.")
        try:
            with open(target, "rb") as handle:
                return handle.read(max_bytes)
        except OSError as exc:
            raise StorageError("Failed to read file from local storage.") from exc

    def delete(self, storage_key: str) -> None:
        target = self._safe_resolve(storage_key)
        try:
            if target.is_file():
                target.unlink()
        except OSError as exc:
            raise StorageError("Failed to delete file from local storage.") from exc
