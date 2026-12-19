"""Comprehensive Stage 2D-2 tests: single-handle verified read, strict UTF-8, empty fast-path, content API & rate limit."""

from __future__ import annotations

import builtins
import hashlib
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api.v1.github import get_github_content_rate_limiter
from app.core.config import Settings, get_settings
from app.github.exceptions import (
    GitHubContentRateLimitError,
    GitHubUnsupportedEncodingError,
)
from app.github.read_service import (
    EMPTY_BYTES_SHA256,
    InMemoryGitHubContentRateLimiter,
    decode_sanitized_utf8_strict,
)
from app.main import app
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
)
from app.models.user import User
from app.services.storage_service import LocalStorageBackend, StorageError
from tests.conftest import register_and_login


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_user_and_repo(
    client: TestClient,
    db: Session,
    *,
    email: str,
    full_name: str = "acme-ai/raiha-2d2",
    github_repo_id: int = 9201,
) -> tuple[dict[str, str], User, GitHubRepository]:
    token_payload = register_and_login(
        client, full_name=email.split("@", 1)[0], email=email
    )
    headers = _auth_headers(token_payload["access_token"])
    user = db.query(User).filter(User.email == email).one()
    owner_login, name = full_name.split("/", 1)
    repo = GitHubRepository(
        owner_id=user.id,
        github_repo_id=github_repo_id,
        full_name=full_name,
        owner_login=owner_login,
        name=name,
        html_url=f"https://github.com/{full_name}",
        default_branch="main",
        is_private=True,
        visibility="private",
        is_accessible=True,
        sync_status="sources_retrieved",
        intelligence_level="sources_redacted",
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return headers, user, repo


def _create_sync(
    db: Session,
    repo: GitHubRepository,
    *,
    commit_sha: str,
    sync_scope: str = "full_pipeline",
    activate: bool = True,
) -> GitHubRepositorySync:
    sync_row = GitHubRepositorySync(
        repository_id=repo.id,
        owner_id=repo.owner_id,
        branch=repo.default_branch,
        commit_sha=commit_sha,
        tree_sha=f"tree-{commit_sha}",
        sync_mode="auto",
        sync_scope=sync_scope,
        files_indexed=(sync_scope != "tree_discovery"),
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(sync_row)
    db.flush()
    if activate:
        repo.active_sync_id = sync_row.id
        repo.last_synced_commit_sha = commit_sha
    db.commit()
    db.refresh(sync_row)
    db.refresh(repo)
    return sync_row


def _persist_sanitized_file(
    db: Session,
    repo: GitHubRepository,
    sync_row: GitHubRepositorySync,
    storage: LocalStorageBackend | None,
    *,
    path: str,
    content_bytes: bytes | None,
    size_bytes: int | None = None,
    sanitized_size_bytes: int | None = None,
    git_mode: str = "100644",
    is_binary: bool = False,
    is_symlink: bool = False,
    is_submodule: bool = False,
    encoding: str | None = "utf-8",
    retrieval_status: str = "retrieved",
    redaction_status: str = "clean",
    redactions_count: int = 0,
    override_key: str | None = None,
    override_sha256: str | None = None,
) -> GitHubRepositoryFile:
    blob_sha = hashlib.sha1(path.encode("utf-8")).hexdigest()
    stored_key = override_key
    sha_val = override_sha256

    if content_bytes is not None:
        raw_sha = hashlib.sha256(content_bytes).hexdigest()
        if sha_val is None:
            sha_val = raw_sha
        if sanitized_size_bytes is None:
            sanitized_size_bytes = len(content_bytes)
        if stored_key is None and len(content_bytes) > 0 and storage is not None:
            target_key = f"github_repos/{repo.owner_id}/{repo.id}/{blob_sha}_{raw_sha[:16]}.txt"
            stored_key = storage.save_bytes_atomic(target_key, content_bytes)

    row = GitHubRepositoryFile(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=repo.owner_id,
        commit_sha=sync_row.commit_sha or "empty",
        path=path,
        git_mode=git_mode,
        blob_sha=blob_sha,
        size_bytes=size_bytes if size_bytes is not None else (sanitized_size_bytes or 0),
        sanitized_size_bytes=sanitized_size_bytes,
        is_binary=is_binary,
        is_symlink=is_symlink,
        is_submodule=is_submodule,
        encoding=encoding,
        retrieval_status=retrieval_status,
        redaction_status=redaction_status,
        sanitized_storage_key=stored_key,
        sanitized_sha256=sha_val,
        redactions_count=redactions_count,
        redaction_findings=[],
        processed_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


# ---------------------------------------------------------------------------
# A. Verified single-handle storage read
# ---------------------------------------------------------------------------


def test_read_verified_bounded_unit_security_and_streaming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalStorageBackend(tmp_path / "vault")
    payload = b"Line 1: hello RAIHA\nLine 2: verified single-handle stream.\n"
    expected_sha = hashlib.sha256(payload).hexdigest()
    key = storage.save_bytes_atomic("github_repos/u1/r1/sample.txt", payload)

    # Full verified read
    full = storage.read_verified_bounded(key, expected_sha256=expected_sha.upper(), max_bytes=1024)
    assert full.data == payload
    assert full.total_bytes == len(payload)
    assert full.truncated is False
    assert full.sha256_hex == expected_sha

    # Bounded truncated read + single-open verification
    target_path = storage.safe_resolve(key)
    open_calls = 0
    orig_open = builtins.open

    def _counting_open(file, *args, **kwargs):
        nonlocal open_calls
        if Path(file) == target_path:
            open_calls += 1
        return orig_open(file, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(builtins, "open", _counting_open)
        part = storage.read_verified_bounded(key, expected_sha256=expected_sha, max_bytes=10)
    assert open_calls == 1
    assert part.data == payload[:10]
    assert part.total_bytes == len(payload)
    assert part.truncated is True
    assert part.sha256_hex == expected_sha

    # Zero-byte max_bytes on non-empty and empty files
    zero_cap = storage.read_verified_bounded(key, expected_sha256=expected_sha, max_bytes=0)
    assert zero_cap.data == b""
    assert zero_cap.total_bytes == len(payload)
    assert zero_cap.truncated is True

    empty_key = storage.save_bytes_atomic("github_repos/u1/r1/empty.txt", b"")
    zero_empty = storage.read_verified_bounded(
        empty_key, expected_sha256=EMPTY_BYTES_SHA256, max_bytes=0
    )
    assert zero_empty.data == b""
    assert zero_empty.total_bytes == 0
    assert zero_empty.truncated is False

    # Large multi-chunk streaming (> 512 KiB) retains only max_bytes in data
    large = (b"0123456789ABCDEF" * 40_000)  # 640 KB (> 9 chunks of 64 KiB)
    large_sha = hashlib.sha256(large).hexdigest()
    large_key = storage.save_bytes_atomic("github_repos/u1/r1/large.bin", large)
    large_res = storage.read_verified_bounded(large_key, expected_sha256=large_sha, max_bytes=128)
    assert len(large_res.data) == 128
    assert large_res.data == large[:128]
    assert large_res.total_bytes == len(large)
    assert large_res.truncated is True
    assert large_res.sha256_hex == large_sha

    # Corrupt digest returns no bytes (raises StorageError)
    with pytest.raises(StorageError):
        storage.read_verified_bounded(key, expected_sha256="f" * 64, max_bytes=64)

    # Missing file & traversal rejected
    with pytest.raises(StorageError):
        storage.read_verified_bounded("github_repos/u1/r1/missing.txt", expected_sha256=expected_sha, max_bytes=64)
    with pytest.raises(StorageError):
        storage.read_verified_bounded("../escape.txt", expected_sha256=expected_sha, max_bytes=64)

    # Invalid SHA-256 or invalid max_bytes
    for bad_sha in ("", "abc", "z" * 64, "0" * 63):
        with pytest.raises(StorageError):
            storage.read_verified_bounded(key, expected_sha256=bad_sha, max_bytes=64)
    for bad_max in (-1, -100, True, False):
        with pytest.raises(StorageError):
            storage.read_verified_bounded(key, expected_sha256=expected_sha, max_bytes=bad_max)  # type: ignore[arg-type]

    # Simulated TOCTOU mid-read replacement fails closed without returning tampered bytes
    disk_file = storage.open_path(key)
    disk_file.write_bytes(b"TAMPERED_" + payload[9:])
    with pytest.raises(StorageError):
        storage.read_verified_bounded(key, expected_sha256=expected_sha, max_bytes=64)


# ---------------------------------------------------------------------------
# B. Strict UTF-8 decoding
# ---------------------------------------------------------------------------


def test_decode_sanitized_utf8_strict_boundaries_and_rejections() -> None:
    # ASCII
    assert decode_sanitized_utf8_strict(b"ascii", truncated=False) == ("ascii", 5)

    # 2-byte ('é' = \xc3\xa9), 3-byte ('✓' = \xe2\x9c\x93), 4-byte ('🚀' = \xf0\x9f\x9a\x80)
    prefix = b"hi:"
    two = "é".encode("utf-8")
    three = "✓".encode("utf-8")
    four = "🚀".encode("utf-8")

    # Full decode succeeds for all
    for ch_str, ch_bytes in (("é", two), ("✓", three), ("🚀", four)):
        txt, nbytes = decode_sanitized_utf8_strict(prefix + ch_bytes, truncated=False)
        assert txt == "hi:" + ch_str
        assert nbytes == len(prefix) + len(ch_bytes)

    # Every incomplete truncation cut trims cleanly ONLY incomplete trailing bytes when truncated=True,
    # and rejects when truncated=False!
    for ch_bytes in (two, three, four):
        for cut in range(1, len(ch_bytes)):
            buf = prefix + ch_bytes[:cut]
            assert decode_sanitized_utf8_strict(buf, truncated=True) == ("hi:", len(prefix))
            with pytest.raises(GitHubUnsupportedEncodingError):
                decode_sanitized_utf8_strict(buf, truncated=False)

    # Zero-byte truncated read
    assert decode_sanitized_utf8_strict(b"", truncated=True) == ("", 0)

    # Reject invalid continuation, invalid start, overlongs, surrogates, out-of-range, and earlier bad bytes
    malformed_samples = [
        b"bad\xc3X",             # invalid continuation after 2-byte lead
        b"bad\xf0\x9fX",         # invalid continuation inside 4-byte sequence
        b"bad\xc0\xaf",          # overlong 2-byte
        b"bad\xc0",              # invalid start byte C0
        b"bad\xc1",              # invalid start byte C1
        b"bad\xf5\x80\x80\x80",  # invalid lead F5 (> U+10FFFF)
        b"bad\xf5",              # invalid start byte F5
        b"bad\x80",              # isolated continuation byte
        b"bad\xe0\x80\xaf",      # overlong 3-byte
        b"bad\xe0\x80",          # truncated overlong 3-byte prefix
        b"bad\xf0\x80\x80\xaf",  # overlong 4-byte
        b"bad\xf0\x80",          # truncated overlong 4-byte prefix
        b"bad\xed\xa0\x80",      # UTF-16 high surrogate U+D800
        b"bad\xed\xbf\xbf",      # UTF-16 low surrogate U+DFFF
        b"bad\xed\xa0",          # truncated surrogate prefix at boundary!
        b"bad\xf4\x90\x80\x80",  # beyond Unicode max U+10FFFF
        b"bad\xf4\x90",          # truncated out-of-range prefix
        b"ok\xffmore\xf0\x9f",   # invalid byte BEFORE valid truncation boundary
    ]
    for sample in malformed_samples:
        for trunc in (False, True):
            with pytest.raises(GitHubUnsupportedEncodingError):
                decode_sanitized_utf8_strict(sample, truncated=trunc)


# ---------------------------------------------------------------------------
# C. Empty-file handling
# ---------------------------------------------------------------------------


def test_stage2d2_empty_file_fast_path_and_fail_closed_variants(
    client: TestClient,
    db_session: Session,
    isolated_storage: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d2_empty@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="c-empty-1")
    storage = LocalStorageBackend(isolated_storage)

    valid_empty_clean = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="__init__.py",
        content_bytes=b"",
        redaction_status="clean",
    )
    valid_empty_redacted = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="redacted_empty.py",
        content_bytes=b"",
        redaction_status="redacted",
    )
    bad_sha_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="bad_sha.py",
        content_bytes=b"",
        override_sha256="a" * 64,
    )
    bad_key_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="bad_key.py",
        content_bytes=b"",
        override_key=f"github_repos/{repo.owner_id}/{repo.id}/unexpected.txt",
    )
    quar_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="quar_empty.py",
        content_bytes=None,
        sanitized_size_bytes=0,
        retrieval_status="failed",
        redaction_status="quarantined",
        override_sha256=EMPTY_BYTES_SHA256,
    )
    bin_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="bin_empty.bin",
        content_bytes=None,
        sanitized_size_bytes=0,
        is_binary=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        override_sha256=EMPTY_BYTES_SHA256,
    )
    sym_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="sym_empty",
        content_bytes=None,
        sanitized_size_bytes=0,
        git_mode="120000",
        is_symlink=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        override_sha256=EMPTY_BYTES_SHA256,
    )
    sub_empty = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="sub_empty",
        content_bytes=None,
        sanitized_size_bytes=0,
        git_mode="160000",
        is_submodule=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        override_sha256=EMPTY_BYTES_SHA256,
    )
    missing_meta = _persist_sanitized_file(
        db_session,
        repo,
        sync1,
        storage,
        path="missing_meta.py",
        content_bytes=None,
        sanitized_size_bytes=10,
        retrieval_status="retrieved",
        redaction_status="clean",
        override_key=None,
        override_sha256=None,
    )
    db_session.commit()

    def _forbid_storage(*args, **kwargs):
        raise AssertionError("Empty-file fast path must not touch storage")

    monkeypatch.setattr(LocalStorageBackend, "read_verified_bounded", _forbid_storage)

    for empty_row in (valid_empty_clean, valid_empty_redacted):
        r = client.get(
            f"/api/v1/github/repositories/{repo.id}/files/{empty_row.id}/content",
            headers=headers,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["content"] == ""
        assert body["returned_bytes"] == 0
        assert body["truncated"] is False

    for bad_row in (
        bad_sha_empty,
        bad_key_empty,
        quar_empty,
        bin_empty,
        sym_empty,
        sub_empty,
        missing_meta,
    ):
        r = client.get(
            f"/api/v1/github/repositories/{repo.id}/files/{bad_row.id}/content",
            headers=headers,
        )
        assert r.status_code == 422, bad_row.path
        assert "GITHUB_FILE_CONTENT_UNAVAILABLE" in r.json()["detail"]


# ---------------------------------------------------------------------------
# D. Content API end-to-end security, snapshot pinning, truncation & headers
# ---------------------------------------------------------------------------


def test_stage2d2_content_api_security_snapshots_truncation_and_headers(
    client: TestClient,
    db_session: Session,
    isolated_storage: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice_h, _, alice_repo = _create_user_and_repo(
        client, db_session, email="stage2d2_alice@example.com", github_repo_id=9301
    )
    bob_h, _, bob_repo = _create_user_and_repo(
        client,
        db_session,
        email="stage2d2_bob@example.com",
        full_name="bob/repo-2",
        github_repo_id=9302,
    )
    storage = LocalStorageBackend(isolated_storage)

    sync1 = _create_sync(db_session, alice_repo, commit_sha="c1-sha")
    run1 = GitHubRepositoryClassificationRun(
        sync_id=sync1.id,
        repository_id=alice_repo.id,
        owner_id=alice_repo.owner_id,
        commit_sha="c1-sha",
        classifier_version="2c.1.0",
        status="completed",
        is_active=True,
    )
    db.add(run1) if False else db_session.add(run1)
    db_session.flush()

    source_text = "def greet() -> str:\n    return 'hello 🚀 world'\n"
    source_bytes = source_text.encode("utf-8")
    f_ok = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        storage,
        path="src/greet.py",
        content_bytes=source_bytes,
        size_bytes=len(source_bytes) + 12,
        redaction_status="redacted",
        redactions_count=1,
    )
    db_session.add(
        GitHubRepositoryFileClassification(
            classification_run_id=run1.id,
            file_id=f_ok.id,
            sync_id=sync1.id,
            repository_id=alice_repo.id,
            owner_id=alice_repo.owner_id,
            path=f_ok.path,
            classification_status="classified",
            primary_language="Python",
            file_category="source",
            detection_method="extension",
            confidence="high",
            classifier_version="2c.1.0",
        )
    )

    f_missing_disk = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        None,
        path="src/missing_disk.py",
        content_bytes=b"abc",
        override_key=f"github_repos/{alice_repo.owner_id}/{alice_repo.id}/gone.txt",
        override_sha256=hashlib.sha256(b"abc").hexdigest(),
    )
    f_tampered = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        storage,
        path="src/tampered.py",
        content_bytes=b"original clean bytes",
    )
    # Tamper disk bytes after storing SHA
    storage.open_path(f_tampered.sanitized_storage_key).write_bytes(b"corrupted bytes!!")

    f_bad_prefix = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        None,
        path="src/wrong_prefix.py",
        content_bytes=b"secret",
        override_key="documents/other_tenant/escape.txt",
        override_sha256=hashlib.sha256(b"secret").hexdigest(),
    )
    storage.save_bytes_atomic("documents/other_tenant/escape.txt", b"secret")

    # Invalid UTF-8 persisted on disk with matching SHA-256 -> must fail 415
    bad_utf8 = b"bad=\xff\xfe\xfd"
    f_bad_utf8 = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        storage,
        path="src/invalid_utf8.txt",
        content_bytes=bad_utf8,
    )
    f_bin_nonempty = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        storage,
        path="assets/logo.png",
        content_bytes=b"\x89PNG\r\n",
        is_binary=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
    )
    f_sym_nonempty = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        None,
        path="links/out",
        content_bytes=None,
        size_bytes=12,
        git_mode="120000",
        is_symlink=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
    )
    f_submod = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        None,
        path="vendor/submod",
        content_bytes=None,
        size_bytes=0,
        git_mode="160000",
        is_submodule=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
    )
    db_session.commit()

    # Spy to ensure verify_sha256 / read_bytes_bounded are NEVER used
    def _forbid_two_step(*args, **kwargs):
        raise AssertionError("Endpoint must use single-handle read_verified_bounded only")

    monkeypatch.setattr(LocalStorageBackend, "verify_sha256", _forbid_two_step)
    monkeypatch.setattr(LocalStorageBackend, "read_bytes_bounded", _forbid_two_step)

    # 1. Valid request, allowlisted envelope, headers & zero key leakage
    res = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content",
        headers=alice_h,
    )
    assert res.status_code == 200
    assert res.headers.get("Cache-Control") == "private, no-store"
    assert res.headers.get("Pragma") == "no-cache"
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    body = res.json()
    assert set(body.keys()) == {
        "repository_id",
        "sync_id",
        "commit_sha",
        "file_id",
        "path",
        "encoding",
        "size_bytes",
        "sanitized_size_bytes",
        "sanitized_sha256",
        "redaction_status",
        "redactions_count",
        "language",
        "category",
        "content",
        "returned_bytes",
        "truncated",
    }
    assert body["content"] == source_text
    assert body["returned_bytes"] == len(source_bytes)
    assert body["truncated"] is False
    assert body["language"] == "Python"
    assert body["category"] == "source"
    raw_text = json.dumps(body)
    assert "sanitized_storage_key" not in raw_text
    assert "github_repos/" not in raw_text
    assert str(isolated_storage) not in raw_text

    # 2. Truncated multibyte boundary via max_bytes clamping
    # source_bytes has "🚀" starting at byte 34 (4 bytes: 34..37) -> cut at 36 splits emoji mid-sequence!
    cut_at = source_bytes.index("🚀".encode("utf-8")) + 2
    capped_settings = Settings(
        database_url=get_settings().database_url,
        test_database_url=get_settings().test_database_url,
        jwt_secret_key=get_settings().jwt_secret_key,
        local_storage_dir=str(isolated_storage),
        github_file_content_max_bytes=max(1024, cut_at),  # Settings enforces >= 1024
        _env_file=None,
    )
    # First test small explicit max_bytes=cut_at splitting the emoji cleanly
    trunc_res = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content?max_bytes={cut_at}",
        headers=alice_h,
    )
    assert trunc_res.status_code == 200
    tbody = trunc_res.json()
    assert tbody["truncated"] is True
    assert tbody["returned_bytes"] == cut_at - 2
    assert tbody["content"].endswith("hello ")

    # Now test oversized max_bytes clamping to configured cap
    long_bytes = ("A" * 1500).encode("utf-8")
    f_long = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync1,
        storage,
        path="src/long.txt",
        content_bytes=long_bytes,
    )
    db_session.commit()
    with monkeypatch.context() as mp:
        mp.setattr("app.api.v1.github.get_settings", lambda: capped_settings)
        cap_res = client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{f_long.id}/content?max_bytes=999999",
            headers=alice_h,
        )
    assert cap_res.status_code == 200
    assert cap_res.json()["returned_bytes"] == capped_settings.github_file_content_max_bytes
    assert cap_res.json()["truncated"] is True

    # Negative max_bytes rejected
    assert (
        client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content?max_bytes=-1",
            headers=alice_h,
        ).status_code
        == 422
    )

    # 3. Auth, cross-user & cross-repo 404 isolation
    assert (
        client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content"
        ).status_code
        == 401
    )
    assert (
        client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content",
            headers=bob_h,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/github/repositories/{bob_repo.id}/files/{f_ok.id}/content",
            headers=bob_h,
        ).status_code
        == 404
    )

    # 4. Missing disk, tampered SHA, wrong prefix, invalid UTF-8, binary, symlink, submodule
    for fail_file, expected_code in (
        (f_missing_disk, 409),
        (f_tampered, 409),
        (f_bad_prefix, 422),
        (f_bad_utf8, 415),
        (f_bin_nonempty, 422),
        (f_sym_nonempty, 422),
        (f_submod, 422),
    ):
        r = client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{fail_file.id}/content",
            headers=alice_h,
        )
        assert r.status_code == expected_code, fail_file.path
        assert str(isolated_storage) not in r.text
        assert "escape.txt" not in r.text

    # 5. Snapshot rotation -> stale sync_id returns 409 GITHUB_SNAPSHOT_CHANGED
    sync2 = _create_sync(db_session, alice_repo, commit_sha="c2-sha")
    f2 = _persist_sanitized_file(
        db_session,
        alice_repo,
        sync2,
        storage,
        path="src/greet.py",
        content_bytes=b"v2 content\n",
    )
    db_session.execute(
        delete(GitHubRepositoryFile).where(GitHubRepositoryFile.sync_id == sync1.id)
    )
    db_session.commit()

    stale = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{f_ok.id}/content?sync_id={sync1.id}",
        headers=alice_h,
    )
    assert stale.status_code == 409
    assert "GITHUB_SNAPSHOT_CHANGED" in stale.json()["detail"]
    assert stale.headers.get("X-GitHub-Active-Sync-Id") == str(sync2.id)

    fresh = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{f2.id}/content?sync_id={sync2.id}",
        headers=alice_h,
    )
    assert fresh.status_code == 200
    assert fresh.json()["content"] == "v2 content\n"


# ---------------------------------------------------------------------------
# E. Per-user sliding-window rate limiter (unit + concurrency + HTTP API)
# ---------------------------------------------------------------------------


def test_github_content_rate_limiter_unit_concurrency_and_eviction() -> None:
    now_holder = [100.0]
    limiter = InMemoryGitHubContentRateLimiter(
        max_requests=3,
        window_seconds=60,
        clock=lambda: now_holder[0],
        max_tracked_users=2,
    )
    u1 = uuid.uuid4()
    u2 = uuid.uuid4()
    u3 = uuid.uuid4()

    for _ in range(3):
        limiter.check(u1)

    with pytest.raises(GitHubContentRateLimitError) as exc_info:
        limiter.check(u1)
    assert exc_info.value.retry_after_seconds == 60

    # Independent per-user bucket
    limiter.check(u2)

    # Expiration after window restores quota and evicts stale buckets safely
    now_holder[0] = 161.0
    limiter.check(u3)
    assert str(u1) not in limiter._buckets  # stale u1 evicted without unbounded growth

    # Concurrent calls cannot bypass max_requests
    conc_limiter = InMemoryGitHubContentRateLimiter(max_requests=5, window_seconds=60)
    shared_user = uuid.uuid4()
    barrier = threading.Barrier(12)
    allowed = 0
    denied = 0
    lock = threading.Lock()

    def _hit(_i: int) -> None:
        nonlocal allowed, denied
        barrier.wait(timeout=5.0)
        try:
            conc_limiter.check(shared_user)
            with lock:
                allowed += 1
        except GitHubContentRateLimitError:
            with lock:
                denied += 1

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(_hit, range(12)))

    assert allowed == 5
    assert denied == 7


def test_stage2d2_content_api_rate_limiting_isolates_users_and_metadata(
    client: TestClient,
    db_session: Session,
    isolated_storage: Path,
) -> None:
    alice_h, _, alice_repo = _create_user_and_repo(
        client, db_session, email="stage2d2_rl_alice@example.com", github_repo_id=9401
    )
    bob_h, _, bob_repo = _create_user_and_repo(
        client,
        db_session,
        email="stage2d2_rl_bob@example.com",
        full_name="bob/rl",
        github_repo_id=9402,
    )
    storage = LocalStorageBackend(isolated_storage)
    s_a = _create_sync(db_session, alice_repo, commit_sha="rl-a")
    s_b = _create_sync(db_session, bob_repo, commit_sha="rl-b")
    f_a = _persist_sanitized_file(
        db_session, alice_repo, s_a, storage, path="a.py", content_bytes=b"a=1\n"
    )
    f_b = _persist_sanitized_file(
        db_session, bob_repo, s_b, storage, path="b.py", content_bytes=b"b=2\n"
    )
    db_session.commit()

    test_limiter = InMemoryGitHubContentRateLimiter(max_requests=3, window_seconds=60)
    app.dependency_overrides[get_github_content_rate_limiter] = lambda: test_limiter
    try:
        for _ in range(3):
            ok = client.get(
                f"/api/v1/github/repositories/{alice_repo.id}/files/{f_a.id}/content",
                headers=alice_h,
            )
            assert ok.status_code == 200

        blocked = client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{f_a.id}/content",
            headers=alice_h,
        )
        assert blocked.status_code == 429
        assert "GITHUB_CONTENT_RATE_LIMITED" in blocked.json()["detail"]
        retry_after = int(blocked.headers["Retry-After"])
        assert retry_after >= 1

        # Bob has an independent limit
        assert (
            client.get(
                f"/api/v1/github/repositories/{bob_repo.id}/files/{f_b.id}/content",
                headers=bob_h,
            ).status_code
            == 200
        )

        # Metadata endpoints remain unaffected while Alice's content limit is exhausted
        assert (
            client.get(
                f"/api/v1/github/repositories/{alice_repo.id}/files",
                headers=alice_h,
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/github/repositories/{alice_repo.id}/tree",
                headers=alice_h,
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/github/repositories/{alice_repo.id}/files/{f_a.id}",
                headers=alice_h,
            ).status_code
            == 200
        )
    finally:
        app.dependency_overrides.pop(get_github_content_rate_limiter, None)
