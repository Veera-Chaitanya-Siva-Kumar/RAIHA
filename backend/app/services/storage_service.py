from pathlib import Path
from typing import Protocol


class StorageError(Exception):
    """Raised when reading, writing, or deleting stored files fails."""


class StorageBackend(Protocol):
    """Abstraction allowing local filesystem storage now and S3-compatible backends later."""

    def save_bytes(self, storage_key: str, data: bytes) -> str:
        """Persist raw bytes under storage_key and return the normalized storage key."""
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

    def open_path(self, storage_key: str) -> Path:
        target = self._safe_resolve(storage_key)
        if not target.is_file():
            raise StorageError("Stored file could not be located.")
        return target

    def delete(self, storage_key: str) -> None:
        target = self._safe_resolve(storage_key)
        try:
            if target.is_file():
                target.unlink()
        except OSError as exc:
            raise StorageError("Failed to delete file from local storage.") from exc
