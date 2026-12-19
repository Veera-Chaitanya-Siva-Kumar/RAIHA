import hashlib
import hmac
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Protocol


class StorageError(Exception):
    """Raised when reading, writing, or deleting stored files fails."""


@dataclass(frozen=True, slots=True)
class VerifiedBoundedRead:
    """Single-handle SHA-256 verified bounded byte slice from local storage."""

    data: bytes
    total_bytes: int
    truncated: bool
    sha256_hex: str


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
        self.root_dir = self._normalize_resolved_path(root_dir.resolve())
        self.root_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _normalize_resolved_path(resolved: Path) -> Path:
        """Strip Windows extended-length drive prefix only from OS-resolved local paths."""
        if os.name == "nt":
            text = str(resolved)
            if (
                len(text) > 6
                and text.startswith("\\\\?\\")
                and not text.startswith("\\\\?\\UNC\\")
                and text[4].isalpha()
                and text[5:7] == ":\\"
            ):
                return Path(text[4:])
        return resolved

    def safe_resolve(self, storage_key: str) -> Path:
        return self._safe_resolve(storage_key)

    def _safe_resolve(self, storage_key: str) -> Path:
        if not isinstance(storage_key, str) or not storage_key or "\x00" in storage_key:
            raise StorageError("Invalid storage key.")
        if storage_key.startswith(("/", "\\")):
            raise StorageError("Absolute or UNC storage keys are not allowed.")

        win_probe = PureWindowsPath(storage_key)
        posix_probe = PurePosixPath(storage_key)
        if win_probe.drive or win_probe.is_absolute() or posix_probe.is_absolute() or ":" in storage_key:
            raise StorageError("Drive-qualified or absolute storage keys are not allowed.")

        segments = storage_key.replace("\\", "/").split("/")
        if any(seg in ("", ".", "..") for seg in segments):
            raise StorageError("Invalid or traversing path segment in storage key.")

        rel_path = PurePosixPath(*segments)
        lexical_target = Path(os.path.normpath(self.root_dir / rel_path))
        if not lexical_target.is_relative_to(self.root_dir):
            raise StorageError("Path traversal attempt blocked.")

        cursor = self.root_dir
        for seg in segments:
            cursor = cursor / seg
            if cursor.is_symlink() or (
                hasattr(os.path, "isjunction") and os.path.isjunction(cursor)
            ):
                raise StorageError("Symlinks and junctions are not permitted in local storage.")
            if not cursor.exists():
                break

        candidate = self._normalize_resolved_path((self.root_dir / rel_path).resolve())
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

    def read_verified_bounded(
        self,
        storage_key: str,
        *,
        expected_sha256: str,
        max_bytes: int,
    ) -> VerifiedBoundedRead:
        """Open file once, verify full-file SHA-256 while streaming, and return <= max_bytes."""
        if (
            not isinstance(expected_sha256, str)
            or len(expected_sha256) != 64
            or any(ch not in "0123456789abcdefABCDEF" for ch in expected_sha256)
        ):
            raise StorageError("Expected SHA-256 digest must be 64 hexadecimal characters.")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
            raise StorageError("max_bytes must be a non-negative integer.")

        expected_norm = expected_sha256.lower()
        target = self._safe_resolve(storage_key)
        chunk_size = 65_536
        hasher = hashlib.sha256()
        buffer = bytearray()
        total_bytes = 0
        remaining = max_bytes

        try:
            with open(target, "rb") as handle:
                st = os.fstat(handle.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise StorageError("Stored object is not a regular file.")
                while True:
                    chunk = handle.read(chunk_size)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    hasher.update(chunk)
                    if remaining > 0:
                        take = chunk[:remaining]
                        buffer.extend(take)
                        remaining -= len(take)
        except StorageError:
            buffer.clear()
            raise
        except OSError as exc:
            buffer.clear()
            raise StorageError("Stored file could not be read.") from exc

        actual_hex = hasher.hexdigest().lower()
        if not hmac.compare_digest(actual_hex, expected_norm):
            buffer.clear()
            raise StorageError("Stored file integrity verification failed.")

        return VerifiedBoundedRead(
            data=bytes(buffer),
            total_bytes=total_bytes,
            truncated=(total_bytes > max_bytes),
            sha256_hex=actual_hex,
        )

    def delete(self, storage_key: str) -> None:
        target = self._safe_resolve(storage_key)
        try:
            if target.is_file():
                target.unlink()
        except OSError as exc:
            raise StorageError("Failed to delete file from local storage.") from exc
