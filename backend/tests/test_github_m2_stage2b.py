"""Comprehensive Stage 2B integration tests (streaming blobs, staging, redaction & cleanup)."""

from __future__ import annotations

import base64
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.github.cleanup import GitHubBlobCleanupManager
from app.github.client import AsyncGitHubClient
from app.github.job_manager import GitHubSyncJobManager
from app.github.secret_scanner import IsolatedSecretScannerExecutor
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.worker import GitHubSyncWorker
from app.main import app
from app.models.github import (
    GitHubBlobCleanupTask,
    GitHubRepository,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 19) -> str:
    return base64.urlsafe_b64encode(bytes([(seed + i) % 256 for i in range(32)])).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _b64_blob_json(raw_bytes: bytes, sha: str) -> dict:
    encoded = base64.b64encode(raw_bytes).decode("ascii")
    return {
        "sha": sha,
        "size": len(raw_bytes),
        "encoding": "base64",
        "content": encoded,
    }


def _hanging_scan_worker(conn, _max_line_length: int) -> None:
    conn.recv()
    time.sleep(30.0)


class _Stage2BFakeGitHubHandler:
    """MockTransport supporting OAuth + trees + streaming Git Blobs + C1/C2 commits."""

    def __init__(self) -> None:
        self.branch = "main"
        self.commit_sha = "commit-c1"
        self.tree_sha = "tree-c1"
        self.rate_limit_on_blob_sha: str | None = None
        self.blob_calls: list[str] = []
        self.repos: dict[str, dict] = {
            "acme-ai/raiha-core": {
                "id": 2001,
                "full_name": "acme-ai/raiha-core",
                "name": "raiha-core",
                "owner": {"login": "acme-ai"},
                "description": "Stage 2B test repository",
                "html_url": "https://github.com/acme-ai/raiha-core",
                "default_branch": "main",
                "private": True,
                "language": "Python",
                "visibility": "private",
            },
            "acme-ai/other-repo": {
                "id": 2002,
                "full_name": "acme-ai/other-repo",
                "name": "other-repo",
                "owner": {"login": "acme-ai"},
                "description": "Second repo for composite FK tests",
                "html_url": "https://github.com/acme-ai/other-repo",
                "default_branch": "main",
                "private": False,
                "language": "Python",
                "visibility": "public",
            },
        }
        self.trees: dict[str, list[dict]] = {
            "tree-c1": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": "blob-readme-1", "size": 40},
                {"path": "src/config.py", "mode": "100644", "type": "blob", "sha": "blob-config-1", "size": 140},
                {"path": "assets/logo.png", "mode": "100644", "type": "blob", "sha": "blob-logo-png", "size": 24},
                {"path": "docs/notes.txt", "mode": "100644", "type": "blob", "sha": "blob-utf16-notes", "size": 44},
                {"path": ".env.production", "mode": "100644", "type": "blob", "sha": "blob-env-secret", "size": 50},
                {"path": "bad/huge.ts", "mode": "100644", "type": "blob", "sha": "blob-oversize-stream", "size": 100},
                {"path": "link-secret", "mode": "120000", "type": "blob", "sha": "blob-symlink", "size": 10},
                {"path": "sub/mod", "mode": "160000", "type": "commit", "sha": "sub-sha", "size": None},
                {"path": "empty.txt", "mode": "100644", "type": "blob", "sha": "blob-empty", "size": 0},
            ],
            "tree-c2": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": "blob-readme-1", "size": 40},
                {"path": "src/config.py", "mode": "100644", "type": "blob", "sha": "blob-config-2", "size": 80},
                {"path": "src/new_module.py", "mode": "100644", "type": "blob", "sha": "blob-new-2", "size": 40},
            ],
            "tree-bad-utf8": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": "blob-readme-1", "size": 40},
                {"path": "bad/malformed.py", "mode": "100644", "type": "blob", "sha": "blob-bad-utf8", "size": 20},
            ],
            "tree-bad-nul": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": "blob-readme-1", "size": 40},
                {"path": "bad/disguised.py", "mode": "100644", "type": "blob", "sha": "blob-nul-bin", "size": 20},
            ],
            "tree-bad-escape": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": "blob-readme-1", "size": 40},
                {"path": "../escape.py", "mode": "100644", "type": "blob", "sha": "blob-escape", "size": 10},
            ],
        }
        self.raw_blobs: dict[str, bytes] = {
            "blob-readme-1": b"\xef\xbb\xbf# RAIHA Core README\nArchitecture notes.\n",
            "blob-config-1": (
                b'GH_PAT = "ghp_LIVELEAKTEST12345678901234567890"\n'
                b'DB = "postgresql://admin:SecretDBPass99!@db.internal:5432/app"\n'
            ),
            "blob-logo-png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbinary!",
            "blob-utf16-notes": b"\xff\xfe" + "Unicode docs note.\n".encode("utf-16-le"),
            "blob-config-2": b"# updated clean config v2\nMODE = 'production'\n",
            "blob-new-2": b"def helper():\n    return 42\n",
            "blob-env-secret": b"SHOULD_NEVER_BE_FETCHED=ghp_123456789012345678901234\n",
            "blob-bad-utf8": b"broken=\xff\xfe\xfd",
            "blob-nul-bin": b"#!/usr/bin/env python\x00\x01\x02binary",
            "blob-oversize-stream": b"A" * 5000,  # exceeds max_file_bytes=2048 even though tree claims size=100!
            "blob-empty": b"",
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login/oauth/access_token":
            return httpx.Response(
                200,
                json={
                    "access_token": "ghu_stage2b_token",
                    "refresh_token": "ghr_stage2b_refresh",
                    "expires_in": 28800,
                    "refresh_token_expires_in": 15811200,
                    "token_type": "bearer",
                },
            )
        if path == "/user":
            return httpx.Response(200, json={"id": 4242, "login": "octo-2b"})
        if path == "/user/installations":
            return httpx.Response(
                200,
                json={"installations": [{"id": 77701, "permissions": {"metadata": "read", "contents": "read"}}]},
            )
        if path.startswith("/repos/"):
            rest = path[len("/repos/") :]
            parts = rest.split("/")
            full_name = f"{parts[0]}/{parts[1]}"
            if len(parts) == 2 and full_name in self.repos:
                return httpx.Response(200, json=self.repos[full_name])
            if len(parts) == 4 and parts[2] == "branches":
                return httpx.Response(
                    200,
                    json={
                        "name": self.branch,
                        "commit": {"sha": self.commit_sha, "commit": {"tree": {"sha": self.tree_sha}}},
                    },
                )
            if len(parts) == 5 and parts[2] == "git" and parts[3] == "trees":
                tsha = parts[4]
                return httpx.Response(
                    200,
                    json={"sha": tsha, "truncated": False, "tree": self.trees.get(tsha, [])},
                )
            if len(parts) == 5 and parts[2] == "git" and parts[3] == "blobs":
                bsha = parts[4]
                self.blob_calls.append(bsha)
                if self.rate_limit_on_blob_sha == bsha:
                    self.rate_limit_on_blob_sha = None
                    return httpx.Response(
                        429,
                        headers={"Retry-After": "15"},
                        json={"message": "Rate limit exceeded"},
                    )
                if bsha == "blob-invalid-b64":
                    return httpx.Response(200, json={"sha": bsha, "encoding": "base64", "content": "!!!not-base64!!!"})
                raw = self.raw_blobs.get(bsha)
                if raw is None:
                    return httpx.Response(404, json={"message": "Not Found"})
                # Intentionally omit Content-Length on oversize stream test to test chunk streaming guard!
                return httpx.Response(200, json=_b64_blob_json(raw, bsha))
        return httpx.Response(404, json={"message": f"Unhandled path: {path}"})


def _make_settings(storage_dir: Path, *, max_file_bytes: int = 2048, max_fetch_files: int = 50) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-stage2b-key-999",
        github_app_client_id="Iv1.stage2btest",
        github_app_client_secret=SecretStr("stage2b-secret-xyz"),
        github_app_slug="raiha-stage2b-test",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(f"k1:{_make_b64_key(23)}"),
        local_storage_dir=str(storage_dir),
        github_sync_max_file_bytes=max_file_bytes,
        github_sync_max_total_source_bytes=1_000_000,
        github_sync_max_fetch_files=max_fetch_files,
        github_sync_blob_concurrency=2,
        github_sync_secret_scanner_timeout_seconds=2.0,
        github_sync_orphan_grace_seconds=60,
    )


@pytest.fixture()
def stage2b_harness(client: TestClient, test_engine, isolated_storage: Path):
    handler = _Stage2BFakeGitHubHandler()
    settings = _make_settings(isolated_storage)
    storage = LocalStorageBackend(isolated_storage)
    async_client = AsyncGitHubClient(
        api_base_url=settings.github_api_base_url,
        oauth_base_url=settings.github_oauth_base_url,
        transport=httpx.MockTransport(handler),
    )
    gh_service = GitHubIntegrationService(settings=settings, client=async_client)
    sync_service = GitHubRepositorySyncService(
        github_service=gh_service,
        storage=storage,
        settings=settings,
    )
    session_factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    app.dependency_overrides[get_github_service] = lambda: gh_service
    yield client, gh_service, sync_service, session_factory, storage, handler, settings
    sync_service.close()
    app.dependency_overrides.pop(get_github_service, None)


def _connect_and_add_repo(client: TestClient, headers: dict[str, str], full_name: str = "acme-ai/raiha-core") -> str:
    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    if client.get("/api/v1/github/connection", headers=headers).json()["connected"] is False:
        raw_state = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
        client.get(
            "/api/v1/github/oauth/callback",
            params={"code": "code-2b", "state": raw_state},
            follow_redirects=False,
        )
    res = client.post("/api/v1/github/repositories", json={"full_name": full_name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


def test_stage2b_e2e_retrieval_redaction_no_leaks_and_fail_closed(stage2b_harness, caplog):
    client, _, sync_service, session_factory, storage, handler, settings = stage2b_harness
    caplog.set_level(logging.DEBUG)

    alice = register_and_login(client, full_name="Alice 2B", email="alice-2b@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    # Default POST /sync (no body) selects Stage 2B source_retrieval
    sync_res = client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    assert sync_res.status_code == 202
    assert sync_res.json()["job_scope"] == "source_retrieval"

    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )
    assert worker.run_once() is True

    # Sensitive .env.production and symlink NEVER requested from Git Blobs API
    assert "blob-env-secret" not in handler.blob_calls
    assert "blob-symlink" not in handler.blob_calls

    status_json = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert status_json["sync_status"] == "sources_retrieved"
    assert status_json["intelligence_level"] == "sources_redacted"
    assert status_json["active_sync_id"] is not None
    first_active_sync_id = status_json["active_sync_id"]
    assert status_json["sync_summary"]["sanitized_bytes_persisted"] > 0
    assert status_json["sync_summary"]["secrets_redacted_total"] == 2
    assert status_json["sync_summary"]["files_retrieved"] == 5  # README.md, src/config.py, assets/logo.png, docs/notes.txt, empty.txt
    assert status_json["sync_summary"]["files_clean"] == 3  # README.md, docs/notes.txt, empty.txt
    assert status_json["sync_summary"]["files_redacted"] == 1
    assert status_json["sync_summary"]["binary_assets_processed"] == 1
    assert status_json["sync_summary"]["skip_reason_counts"]["oversize"] >= 1
    assert status_json["sync_summary"]["quarantine_reason_counts"] == {}
    assert status_json["sync_summary"]["failure_reason_counts"] == {}

    with session_factory() as db:
        files = list(db.scalars(select(GitHubRepositoryFile)).all())
        by_path = {f.path: f for f in files}
        assert by_path[".env.production"].redaction_status == "blocked"
        assert by_path[".env.production"].sanitized_storage_key is None
        assert by_path["bad/huge.ts"].skip_reason == "oversize"
        assert by_path["README.md"].encoding == "utf-8-bom"
        assert by_path["docs/notes.txt"].encoding == "utf-16-le"
        assert by_path["empty.txt"].retrieval_status == "retrieved"
        assert by_path["empty.txt"].sanitized_storage_key is None

        logo_row = by_path["assets/logo.png"]
        assert logo_row.retrieval_status == "retrieved"
        assert logo_row.is_binary is True
        assert logo_row.redaction_status == "not_applicable"
        assert logo_row.sanitized_storage_key is not None
        assert logo_row.sanitized_storage_key.startswith("github_binary_assets/")
        assert storage.verify_sha256(logo_row.sanitized_storage_key, logo_row.sanitized_sha256)

        cfg = by_path["src/config.py"]
        assert cfg.retrieval_status == "retrieved"
        assert cfg.redaction_status == "redacted"
        assert cfg.redactions_count == 2
        assert storage.verify_sha256(cfg.sanitized_storage_key, cfg.sanitized_sha256)

        persisted_text = storage.open_path(cfg.sanitized_storage_key).read_text("utf-8")
        assert "[REDACTED_SECRET:GITHUB_TOKEN]" in persisted_text
        assert "[REDACTED_SECRET:DB_CREDENTIAL]" in persisted_text

        # Critical anti-leak check across ALL disk storage, DB rows, and logs
        for leak in ("ghp_LIVELEAKTEST12345678901234567890", "SecretDBPass99!"):
            assert leak not in persisted_text
            assert leak not in repr(files)
            assert leak not in caplog.text
            assert leak not in str(status_json)

    # Binary assets must be blocked from text file content preview endpoint
    logo_content_res = client.get(
        f"/api/v1/github/repositories/{repo_id}/files/{logo_row.id}/content",
        headers=headers,
    )
    assert logo_content_res.status_code == 422
    assert "GITHUB_FILE_CONTENT_UNAVAILABLE" in logo_content_res.json()["detail"]

    # Strict contract: corrupt UTF-8, disguised NUL binary, and unsafe Git path MUST fail sync and preserve prior active snapshot
    for bad_commit, bad_tree, expected_err in (
        ("commit-bad-utf8", "tree-bad-utf8", "UNSUPPORTED_ENCODING"),
        ("commit-bad-nul", "tree-bad-nul", "GITHUB_SYNC_RETRIEVAL_INCOMPLETE"),
        ("commit-bad-escape", "tree-bad-escape", "INVALID_GIT_PATH"),
    ):
        handler.commit_sha = bad_commit
        handler.tree_sha = bad_tree
        client.post(
            f"/api/v1/github/repositories/{repo_id}/sync",
            json={"mode": "force_full"},
            headers=headers,
        )
        assert worker.run_once() is True
        st_bad = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
        assert st_bad["sync_status"] == "failed"
        assert st_bad["latest_job"]["status"] == "failed"
        assert st_bad["latest_job"]["error_code"] == expected_err
        assert st_bad["active_sync_id"] == first_active_sync_id
    assert "blob-escape" not in handler.blob_calls


def test_composite_ownership_constraints_enforced_by_postgres(stage2b_harness):
    client, _, sync_service, session_factory, storage, _, settings = stage2b_harness
    alice = register_and_login(client, full_name="Alice", email="alice-fk@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_a_id = uuid.UUID(_connect_and_add_repo(client, headers, "acme-ai/raiha-core"))
    repo_b_id = uuid.UUID(_connect_and_add_repo(client, headers, "acme-ai/other-repo"))

    client.post(f"/api/v1/github/repositories/{repo_a_id}/sync", headers=headers)
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )
    worker.run_once()

    with session_factory() as db:
        repo_a = db.get(GitHubRepository, repo_a_id)
        sync_a_id = repo_a.active_sync_id
        assert sync_a_id is not None

        # Repository B MUST NOT activate Repository A's snapshot
        repo_b = db.get(GitHubRepository, repo_b_id)
        repo_b.active_sync_id = sync_a_id
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # File belonging to Repository B MUST NOT attach to Repository A's sync snapshot
        db.add(
            GitHubRepositoryFile(
                sync_id=sync_a_id,
                repository_id=repo_b_id,
                owner_id=repo_a.owner_id,
                commit_sha="commit-c1",
                path="stolen.py",
                git_mode="100644",
                retrieval_status="retrieved",
                redaction_status="clean",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_commit_scoped_staging_rate_limit_retry_shared_blobs_and_hash_recheck(stage2b_harness):
    client, gh_service, sync_service, session_factory, storage, handler, settings = stage2b_harness
    alice = register_and_login(client, full_name="Alice", email="alice-stage@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )
    # 1. Complete C1 sync -> active_sync_id = S1
    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    assert worker.run_once() is True

    with session_factory() as db:
        repo = db.get(GitHubRepository, uuid.UUID(repo_id))
        sync_c1_id = repo.active_sync_id
        readme_c1 = db.scalar(
            select(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == sync_c1_id,
                GitHubRepositoryFile.path == "README.md",
            )
        )
        cfg_c1 = db.scalar(
            select(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == sync_c1_id,
                GitHubRepositoryFile.path == "src/config.py",
            )
        )
        readme_key = readme_c1.sanitized_storage_key
        old_cfg_key = cfg_c1.sanitized_storage_key

    # 2. Advance remote to C2, enqueue sync, inject 429 on src/new_module.py mid-run
    handler.commit_sha = "commit-c2"
    handler.tree_sha = "tree-c2"
    handler.rate_limit_on_blob_sha = "blob-new-2"
    handler.blob_calls.clear()

    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    assert worker.run_once() is True

    # While retrying C2: active_sync_id STILL points to C1 (ZERO mixed snapshot!)
    # Advance branch to C3 during backoff -> retry MUST remain pinned to C2!
    handler.commit_sha = "commit-c3-ignored-during-retry"
    handler.tree_sha = "tree-c3-ignored"
    with session_factory() as db:
        repo = db.get(GitHubRepository, uuid.UUID(repo_id))
        assert repo.active_sync_id == sync_c1_id
        assert repo.last_synced_commit_sha == "commit-c1"
        job = db.scalar(select(GitHubSyncJob).order_by(GitHubSyncJob.created_at.desc()))
        assert job.status == "queued"
        job.next_retry_at = datetime.now(timezone.utc)
        db.commit()

        # Verify Constraint 3B: tamper with staged blob-config-2 on disk so retry MUST reprocess it
        staging_row = db.scalar(
            select(GitHubRepositorySync).where(GitHubRepositorySync.status == "staging")
        )
        staged_cfg2 = db.scalar(
            select(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == staging_row.id,
                GitHubRepositoryFile.path == "src/config.py",
            )
        )
        if staged_cfg2 is not None and staged_cfg2.sanitized_storage_key:
            storage.open_path(staged_cfg2.sanitized_storage_key).write_bytes(b"corrupted!")

    handler.blob_calls.clear()
    assert worker.run_once() is True

    # Verify README.md unchanged blob was carried over cleanly without re-download
    assert "blob-readme-1" not in handler.blob_calls
    # Corrupted staged src/config.py WAS re-downloaded & healed on retry!
    assert "blob-config-2" in handler.blob_calls
    assert "blob-new-2" in handler.blob_calls

    with session_factory() as db:
        repo = db.get(GitHubRepository, uuid.UUID(repo_id))
        # Activated snapshot MUST be pinned commit-c2 (never commit-c3)
        assert repo.last_synced_commit_sha == "commit-c2"
        assert repo.active_sync_id != sync_c1_id

    # Run cleanup tick: shared readme_key MUST STILL EXIST; obsolete old_cfg_key MUST BE DELETED
    assert worker.run_once() is True
    assert storage.open_path(readme_key).is_file()
    assert not (storage.root_dir / old_cfg_key).exists()


def test_abandoned_staging_cleanup_quarantine_budget_and_orphan_reconciliation(stage2b_harness):
    client, gh_service, _, session_factory, storage, handler, settings = stage2b_harness
    alice = register_and_login(client, full_name="Alice", email="alice-clean@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    # 0. Establish initial valid snapshot first so quarantine preserves prior snapshot safely
    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    clean_worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=stage2b_harness[2],
        storage=storage,
        settings=settings,
    )
    assert clean_worker.run_once() is True
    initial_status = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    preserved_active_id = initial_status["active_sync_id"]
    assert preserved_active_id is not None

    # 1. Fail-closed quarantine when scanner process hits hard timeout
    hung_scanner = IsolatedSecretScannerExecutor(
        timeout_seconds=0.3,
        child_target=_hanging_scan_worker,
    )
    timeout_sync = GitHubRepositorySyncService(
        github_service=gh_service,
        storage=storage,
        scanner=hung_scanner,
        settings=settings,
    )
    try:
        client.post(
            f"/api/v1/github/repositories/{repo_id}/sync",
            json={"mode": "force_full"},
            headers=headers,
        )
        w = GitHubSyncWorker(
            session_factory=session_factory,
            sync_service=timeout_sync,
            storage=storage,
            settings=settings,
        )
        assert w.run_once() is True
    finally:
        timeout_sync.close()

    st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st["sync_status"] == "failed"
    assert st["latest_job"]["status"] == "failed"
    assert st["latest_job"]["error_code"] == "SECRET_REDACTION_FAILED"
    assert st["active_sync_id"] == preserved_active_id
    assert st["sync_summary"]["files_quarantined"] >= 1
    assert st["sync_summary"]["quarantine_reason_counts"]["SECRET_REDACTION_FAILED"] >= 1
    assert st["sync_summary"]["failure_reason_counts"]["SECRET_REDACTION_FAILED"] >= 1
    assert "FILES_QUARANTINED_OR_FAILED" in st["sync_summary"]["partial_reasons"]
    hist_q = client.get(f"/api/v1/github/repositories/{repo_id}/sync-history", headers=headers).json()
    assert hist_q["items"][0]["status"] == "failed"
    assert hist_q["items"][0]["sanitized_bytes_persisted"] == 0

    # 2. Abandoned staging cleanup protects shared objects while removing orphaned staging artifacts
    with session_factory() as db:
        repo = db.get(GitHubRepository, uuid.UUID(repo_id))
        active_id = repo.active_sync_id
        # Simulate staged row sharing key with active snapshot vs standalone staged key
        shared_key = storage.save_bytes_atomic(f"github_repos/{repo.owner_id}/{repo.id}/shared.txt", b"ok")
        solo_key = storage.save_bytes_atomic(f"github_repos/{repo.owner_id}/{repo.id}/solo_abandoned.txt", b"ok")
        db.add(
            GitHubRepositoryFile(
                sync_id=active_id,
                repository_id=repo.id,
                owner_id=repo.owner_id,
                commit_sha="commit-c1",
                path="shared.txt",
                git_mode="100644",
                retrieval_status="retrieved",
                redaction_status="clean",
                sanitized_storage_key=shared_key,
            )
        )
        abandoned = GitHubRepositorySync(
            repository_id=repo.id,
            owner_id=repo.owner_id,
            branch="main",
            commit_sha="commit-abandoned",
            tree_sha="tree-abandoned",
            status="staging",
        )
        db.add(abandoned)
        db.flush()
        for p, k in (("shared.txt", shared_key), ("solo.txt", solo_key)):
            db.add(
                GitHubRepositoryFile(
                    sync_id=abandoned.id,
                    repository_id=repo.id,
                    owner_id=repo.owner_id,
                    commit_sha="commit-abandoned",
                    path=p,
                    git_mode="100644",
                    retrieval_status="retrieved",
                    redaction_status="clean",
                    sanitized_storage_key=k,
                )
            )
        db.commit()

    # Enqueue & trigger cleanup directly
    mgr = GitHubSyncJobManager()
    with session_factory() as db:
        stale_sync = db.scalar(
            select(GitHubRepositorySync).where(GitHubRepositorySync.status == "staging")
        )
        mgr._cleanup_stale_staging_for_repository(
            db, repository_id=uuid.UUID(repo_id), exclude_job_id=uuid.uuid4()
        )
        db.commit()
        GitHubBlobCleanupManager().process_due_tasks(db, storage=storage)

    assert (storage.root_dir / shared_key).exists()
    assert not (storage.root_dir / solo_key).exists()

    # 3. Orphan reconciliation preserves files inside grace window and cleans old orphans + .tmp_*
    with session_factory() as db:
        repo = db.get(GitHubRepository, uuid.UUID(repo_id))
        old_orphan = f"github_repos/{repo.owner_id}/{repo.id}/old_orphan.txt"
        fresh_orphan = f"github_repos/{repo.owner_id}/{repo.id}/fresh_orphan.txt"
        old_tmp = f"github_repos/{repo.owner_id}/{repo.id}/.tmp_crashed"
        storage.save_bytes_atomic(old_orphan, b"old")
        storage.save_bytes_atomic(fresh_orphan, b"fresh")
        storage.save_bytes_atomic(old_tmp, b"tmp")
        past = time.time() - 7200
        os.utime(storage.root_dir / old_orphan, (past, past))
        os.utime(storage.root_dir / old_tmp, (past, past))

        removed = GitHubBlobCleanupManager().reconcile_orphaned_blobs(
            db, storage=storage, grace_seconds=3600
        )
        assert removed == 2
        assert not (storage.root_dir / old_orphan).exists()
        assert not (storage.root_dir / old_tmp).exists()
        assert (storage.root_dir / fresh_orphan).exists()

    # 4. Repository delete enqueues blob cleanup & clears active_sync_id safely
    del_res = client.delete(f"/api/v1/github/repositories/{repo_id}", headers=headers)
    assert del_res.status_code == 204
    with session_factory() as db:
        GitHubBlobCleanupManager().process_due_tasks(db, storage=storage)
    assert not (storage.root_dir / shared_key).exists()


def test_budget_limit_prevents_overfetch(stage2b_harness):
    client, gh_service, _, session_factory, storage, _, isolated_dir = (
        stage2b_harness[0],
        stage2b_harness[1],
        stage2b_harness[2],
        stage2b_harness[3],
        stage2b_harness[4],
        stage2b_harness[5],
        stage2b_harness[4].root_dir,
    )
    capped_settings = _make_settings(isolated_dir, max_file_bytes=2048, max_fetch_files=1)
    capped_sync = GitHubRepositorySyncService(
        github_service=gh_service,
        storage=storage,
        settings=capped_settings,
    )
    alice = register_and_login(client, full_name="Alice", email="alice-budget@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=capped_sync,
        storage=storage,
        settings=capped_settings,
    )
    try:
        assert worker.run_once() is True
    finally:
        capped_sync.close()

    st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st["sync_status"] == "failed"
    assert st["active_sync_id"] is None
    assert st["latest_job"]["status"] == "failed"
    assert st["latest_job"]["error_code"] == "RETRIEVAL_BUDGET_EXCEEDED"
    assert st["sync_summary"]["files_retrieved"] == 1
    assert "RETRIEVAL_BUDGET_REACHED" in st["sync_summary"]["partial_reasons"]


def test_transient_http_429_5xx_scanner_and_storage_retries_with_jitter(stage2b_harness, monkeypatch):
    from app.github.client import AsyncGitHubClient
    from app.github.exceptions import GitHubSecretRedactionError
    from app.services.storage_service import StorageError

    client, _, _, session_factory, storage, base_handler, isolated_dir = (
        stage2b_harness[0],
        stage2b_harness[1],
        stage2b_harness[2],
        stage2b_harness[3],
        stage2b_harness[4],
        stage2b_harness[5],
        stage2b_harness[4].root_dir,
    )

    flaky_attempts: dict[str, int] = {"429": 0, "503": 0}

    def _flaky_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/git/blobs/blob-readme-1" in path and flaky_attempts["429"] == 0:
            flaky_attempts["429"] += 1
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"message": "slow down"})
        if "/git/blobs/blob-logo-png" in path and flaky_attempts["503"] == 0:
            flaky_attempts["503"] += 1
            return httpx.Response(503, json={"message": "temporary upstream outage"})
        return base_handler(request)

    retry_settings = Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-stage2b-retry-key",
        github_app_client_id="Iv1.stage2bretry",
        github_app_client_secret=SecretStr("stage2b-retry-xyz"),
        github_app_slug="raiha-stage2b-retry",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(f"k1:{_make_b64_key(27)}"),
        local_storage_dir=str(isolated_dir),
        github_sync_max_file_bytes=2048,
        github_sync_max_total_source_bytes=1_000_000,
        github_sync_max_fetch_files=50,
        github_sync_blob_concurrency=2,
        github_sync_secret_scanner_startup_timeout_seconds=10.0,
        github_sync_secret_scanner_timeout_seconds=4.0,
        github_sync_http_max_retries=2,
        github_sync_http_retry_base_seconds=0.02,
        github_sync_http_retry_max_sleep_seconds=0.1,
    )
    retry_client = AsyncGitHubClient(
        api_base_url=retry_settings.github_api_base_url,
        oauth_base_url=retry_settings.github_oauth_base_url,
        transport=httpx.MockTransport(_flaky_handler),
        http_max_retries=2,
        http_retry_base_seconds=0.02,
        http_retry_max_sleep_seconds=0.1,
    )
    retry_gh_service = GitHubIntegrationService(settings=retry_settings, client=retry_client)
    retry_sync = GitHubRepositorySyncService(
        github_service=retry_gh_service,
        storage=storage,
        settings=retry_settings,
    )
    app.dependency_overrides[get_github_service] = lambda: retry_gh_service
    try:
        alice = register_and_login(client, full_name="Alice Retry", email="alice-retry-all@example.com")
        headers = _auth_headers(alice["access_token"])
        repo_id = _connect_and_add_repo(client, headers)

        real_scanner = retry_sync._get_scanner()
        orig_scan = real_scanner.scan_and_verify
        scan_failures = {"count": 0}

        def _flaky_scan(raw_text: str):
            if scan_failures["count"] == 0:
                scan_failures["count"] += 1
                raise GitHubSecretRedactionError("Isolated secret scanner subprocess exited transiently.")
            return orig_scan(raw_text)

        monkeypatch.setattr(real_scanner, "scan_and_verify", _flaky_scan)

        orig_save = storage.save_bytes_atomic
        storage_failures = {"count": 0}

        def _flaky_save(key: str, data: bytes) -> str:
            if storage_failures["count"] == 0 and key.startswith("github_binary_assets/"):
                storage_failures["count"] += 1
                raise StorageError("Transient filesystem sharing violation.")
            return orig_save(key, data)

        monkeypatch.setattr(storage, "save_bytes_atomic", _flaky_save)

        client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
        worker = GitHubSyncWorker(
            session_factory=session_factory,
            sync_service=retry_sync,
            storage=storage,
            settings=retry_settings,
        )
        assert worker.run_once() is True

        assert flaky_attempts == {"429": 1, "503": 1}
        assert scan_failures["count"] == 1
        assert storage_failures["count"] == 1

        st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
        assert st["sync_status"] == "sources_retrieved"
        assert st["active_sync_id"] is not None
        assert st["sync_summary"]["binary_assets_processed"] == 1

        # Binary orphan cleanup under github_binary_assets/
        with session_factory() as db:
            repo = db.get(GitHubRepository, uuid.UUID(repo_id))
            old_bin_orphan = f"github_binary_assets/{repo.owner_id}/{repo.id}/stale_orphan.bin"
            orig_save(old_bin_orphan, b"orphan-binary")
            past = time.time() - 7200
            os.utime(storage.root_dir / old_bin_orphan, (past, past))
            removed = GitHubBlobCleanupManager().reconcile_orphaned_blobs(
                db, storage=storage, grace_seconds=3600
            )
            assert removed >= 1
            assert not (storage.root_dir / old_bin_orphan).exists()
    finally:
        retry_sync.close()
        app.dependency_overrides.pop(get_github_service, None)
