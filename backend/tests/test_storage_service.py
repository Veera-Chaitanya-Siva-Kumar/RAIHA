"""Focused regression tests for LocalStorageBackend concurrency, Windows prefix normalization, and containment."""

from __future__ import annotations

import hashlib
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services.storage_service import LocalStorageBackend, StorageError


def test_concurrent_save_bytes_atomic_same_new_directory(tmp_path: Path) -> None:
    """Exercise concurrent saves racing to create the same new nested directory."""
    storage = LocalStorageBackend(tmp_path / "vault")
    owner_id = str(uuid.uuid4())
    workers = 8
    rounds = 25

    for round_idx in range(rounds):
        repo_id = f"repo-{round_idx}-{uuid.uuid4().hex[:8]}"
        barrier = threading.Barrier(workers)

        def _write_one(worker_idx: int) -> tuple[str, bytes, str]:
            payload = f"round={round_idx};worker={worker_idx};data=ok\n".encode("utf-8")
            digest = hashlib.sha256(payload).hexdigest()
            key = f"github_repos/{owner_id}/{repo_id}/blob_{worker_idx}_{digest[:12]}.txt"
            barrier.wait(timeout=5.0)
            stored_key = storage.save_bytes_atomic(key, payload)
            return stored_key, payload, digest

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_write_one, range(workers)))

        for stored_key, payload, digest in results:
            assert storage.verify_sha256(stored_key, digest) is True
            assert storage.read_bytes_bounded(stored_key, 1024) == payload


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length prefix normalization test")
def test_windows_extended_prefix_resolution_and_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_vault = tmp_path / "win_vault"
    ext_root = Path(f"\\\\?\\{raw_vault.resolve()}")
    storage = LocalStorageBackend(ext_root)

    key = "github_repos/owner-a/repo-a/config.txt"
    payload = b"clean=true\n"
    stored_key = storage.save_bytes_atomic(key, payload)
    assert stored_key == key
    assert storage.verify_sha256(stored_key, hashlib.sha256(payload).hexdigest()) is True
    assert storage.read_bytes_bounded(stored_key, 64) == payload

    # Simulate CPython ntpath.realpath returning \\?\<drive>:\... while root_dir is <drive>:\...
    orig_resolve = Path.resolve

    def _simulated_race_resolve(self: Path, strict: bool = False) -> Path:
        resolved = orig_resolve(self, strict=strict)
        if str(resolved).endswith("raced_file.txt"):
            return Path(f"\\\\?\\{resolved}")
        return resolved

    monkeypatch.setattr(Path, "resolve", _simulated_race_resolve)
    raced_key = storage.save_bytes_atomic("github_repos/owner-b/repo-b/raced_file.txt", b"raced")
    assert raced_key == "github_repos/owner-b/repo-b/raced_file.txt"

    # User-supplied \\?\ paths MUST still be rejected strictly
    with pytest.raises(StorageError):
        storage.save_bytes_atomic(f"\\\\?\\{raw_vault}\\github_repos\\escape.txt", b"nope")


def test_blocks_traversal_absolute_drive_unc_and_nul_keys(tmp_path: Path) -> None:
    storage = LocalStorageBackend(tmp_path / "vault")

    dangerous_keys = [
        "",
        "bad\x00key.txt",
        "../escape.txt",
        "nested/../../escape.txt",
        "nested\\..\\..\\escape.txt",
        ".",
        "./secret.txt",
        "a/./b.txt",
        "a//b.txt",
        "trailing/",
        "/etc/passwd",
        "\\Windows\\win.ini",
        "C:\\temp\\escape.txt",
        "C:escape.txt",
        "D:/escape.txt",
        "dir/file:ads_stream",
        "\\\\server\\share\\file.txt",
        "//server/share/file.txt",
        "\\\\?\\C:\\Windows\\win.ini",
        "\\\\.\\NUL",
    ]

    for bad_key in dangerous_keys:
        with pytest.raises(StorageError, match="."):
            storage.save_bytes(bad_key, b"x")
        with pytest.raises(StorageError, match="."):
            storage.save_bytes_atomic(bad_key, b"x")
        with pytest.raises(StorageError, match="."):
            storage.open_path(bad_key)
        with pytest.raises(StorageError, match="."):
            storage.read_bytes_bounded(bad_key, 16)
        with pytest.raises(StorageError, match="."):
            storage.delete(bad_key)
        assert storage.verify_sha256(bad_key, "0" * 64) is False


def test_blocks_symlink_and_junction_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    secret_file = outside / "secret.txt"
    secret_file.write_bytes(b"TOP_SECRET_VALUE")

    storage = LocalStorageBackend(tmp_path / "vault")
    link_path = storage.root_dir / "linked_out"

    link_created = False
    try:
        os.symlink(outside, link_path, target_is_directory=True)
        link_created = True
    except (OSError, NotImplementedError):
        if os.name == "nt":
            try:
                import _winapi

                _winapi.CreateJunction(str(outside), str(link_path))
                link_created = True
            except (OSError, NotImplementedError):
                link_created = False

    if not link_created:
        pytest.skip("Environment lacks OS privilege to create symlinks or NTFS junctions.")

    for target_key in ("linked_out/secret.txt", "linked_out/new_write.txt"):
        with pytest.raises(StorageError):
            storage.open_path(target_key)
        with pytest.raises(StorageError):
            storage.read_bytes_bounded(target_key, 64)
        with pytest.raises(StorageError):
            storage.save_bytes(target_key, b"OVERWRITE")
        with pytest.raises(StorageError):
            storage.save_bytes_atomic(target_key, b"OVERWRITE")
        with pytest.raises(StorageError):
            storage.delete(target_key)
        assert storage.verify_sha256(
            target_key, hashlib.sha256(b"TOP_SECRET_VALUE").hexdigest()
        ) is False

    assert secret_file.read_bytes() == b"TOP_SECRET_VALUE"
    assert not (outside / "new_write.txt").exists()


def test_atomic_overwrite_leaves_no_temp_files(tmp_path: Path) -> None:
    storage = LocalStorageBackend(tmp_path / "vault")
    key = "docs/report.txt"
    storage.save_bytes_atomic(key, b"v1")
    storage.save_bytes_atomic(key, b"v2-updated")

    assert storage.verify_sha256(key, hashlib.sha256(b"v2-updated").hexdigest()) is True
    assert storage.read_bytes_bounded(key, 64) == b"v2-updated"
    siblings = [p.name for p in (storage.root_dir / "docs").iterdir()]
    assert siblings == ["report.txt"]
