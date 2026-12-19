"""Comprehensive Stage 2C-3 integration tests (service, worker dispatch, snapshot isolation & APIs)."""

from __future__ import annotations

import base64
import hashlib
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.core.database import get_db
from app.github.classification_service import RepositoryClassificationService
from app.github.client import AsyncGitHubClient
from app.github.job_manager import GitHubSyncJobManager
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.worker import GitHubSyncWorker
from app.main import app
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 31) -> str:
    return base64.urlsafe_b64encode(bytes([(seed + i) % 256 for i in range(32)])).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _b64_blob_json(raw_bytes: bytes, sha: str) -> dict:
    return {
        "sha": sha,
        "size": len(raw_bytes),
        "encoding": "base64",
        "content": base64.b64encode(raw_bytes).decode("ascii"),
    }


class _SpyLocalStorage(LocalStorageBackend):
    """Records read_bytes_bounded calls so tests prove unverified/blocked files are never read."""

    def __init__(self, root_dir: Path) -> None:
        super().__init__(root_dir)
        self.bounded_read_keys: list[str] = []

    def read_bytes_bounded(self, storage_key: str, max_bytes: int) -> bytes:
        self.bounded_read_keys.append(storage_key)
        return super().read_bytes_bounded(storage_key, max_bytes)


class _Stage2C3FakeGitHubHandler:
    """MockTransport supporting OAuth + trees + Git blobs + call counters for C1/C2 commits."""

    def __init__(self) -> None:
        self.branch = "main"
        self.commit_sha = "commit-2c-c1"
        self.tree_sha = "tree-2c-c1"
        self.api_calls: list[str] = []
        self.repos: dict[str, dict] = {
            "acme-ai/raiha-2c": {
                "id": 3001,
                "full_name": "acme-ai/raiha-2c",
                "name": "raiha-2c",
                "owner": {"login": "acme-ai"},
                "description": "Stage 2C integration repository",
                "html_url": "https://github.com/acme-ai/raiha-2c",
                "default_branch": "main",
                "private": True,
                "language": None,
                "visibility": "private",
            }
        }
        self.trees: dict[str, list[dict]] = {
            "tree-2c-c1": [
                {"path": "pyproject.toml", "mode": "100644", "type": "blob", "sha": "b-pyproj", "size": 120},
                {"path": "src/app.py", "mode": "100644", "type": "blob", "sha": "b-app", "size": 180},
                {"path": "tests/test_app.py", "mode": "100644", "type": "blob", "sha": "b-test", "size": 80},
                {"path": ".github/workflows/ci.yml", "mode": "100644", "type": "blob", "sha": "b-ci", "size": 90},
                {"path": ".env.production", "mode": "100644", "type": "blob", "sha": "b-env", "size": 40},
                {"path": "assets/logo.png", "mode": "100644", "type": "blob", "sha": "b-png", "size": 16},
                {"path": "assets/app.min.js", "mode": "100644", "type": "blob", "sha": "b-min", "size": 30},
            ],
            "tree-2c-c2": [
                {"path": "package.json", "mode": "100644", "type": "blob", "sha": "b-pkg2", "size": 120},
                {"path": "src/index.ts", "mode": "100644", "type": "blob", "sha": "b-ts2", "size": 240},
            ],
        }
        self.raw_blobs: dict[str, bytes] = {
            "b-pyproj": b'[project]\nname = "raiha-svc"\ndependencies = ["fastapi>=0.115", "pydantic>=2.10"]\n',
            "b-app": b'from fastapi import FastAPI\nAPP = FastAPI()\nTOKEN = "ghp_TESTREDACT2C31234567890123456789"\n',
            "b-test": b"def test_ok():\n    assert True\n",
            "b-ci": b"on: [push]\njobs:\n  test:\n    steps:\n      - uses: actions/setup-python@v5\n",
            "b-env": b"SHOULD_NOT_FETCH=1\n",
            "b-png": b"\x89PNG\r\n\x1a\nfake-png",
            "b-min": b"console.log(1);",
            "b-pkg2": b'{"name":"web","dependencies":{"next":"16.5.1","react":"19.0.0"}}',
            "b-ts2": b"export const answer = (name: string): string => `hello ${name}`;\n",
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.api_calls.append(f"{request.method} {path}")
        if path == "/login/oauth/access_token":
            return httpx.Response(
                200,
                json={
                    "access_token": "ghu_stage2c_token",
                    "refresh_token": "ghr_stage2c_refresh",
                    "expires_in": 28800,
                    "refresh_token_expires_in": 15811200,
                    "token_type": "bearer",
                },
            )
        if path == "/user":
            return httpx.Response(200, json={"id": 5151, "login": "octo-2c"})
        if path == "/user/installations":
            return httpx.Response(
                200,
                json={"installations": [{"id": 88801, "permissions": {"metadata": "read", "contents": "read"}}]},
            )
        if path.startswith("/repos/"):
            parts = path.strip("/").split("/")
            full_name = f"{parts[1]}/{parts[2]}"
            if len(parts) == 3:
                return httpx.Response(200, json=self.repos[full_name])
            if len(parts) == 5 and parts[3] == "branches":
                return httpx.Response(
                    200,
                    json={
                        "name": self.branch,
                        "commit": {"sha": self.commit_sha, "commit": {"tree": {"sha": self.tree_sha}}},
                    },
                )
            if len(parts) == 6 and parts[3] == "git" and parts[4] == "trees":
                tsha = parts[5]
                return httpx.Response(
                    200,
                    json={"sha": tsha, "truncated": False, "tree": self.trees.get(tsha, [])},
                )
            if len(parts) == 6 and parts[3] == "git" and parts[4] == "blobs":
                bsha = parts[5]
                raw = self.raw_blobs.get(bsha)
                if raw is None:
                    return httpx.Response(404, json={"message": "Not Found"})
                return httpx.Response(200, json=_b64_blob_json(raw, bsha))
        return httpx.Response(404, json={"message": f"Unhandled path: {path}"})


def _make_settings(storage_dir: Path, *, batch_size: int = 10) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-stage2c3-key-777",
        github_app_client_id="Iv1.stage2ctest",
        github_app_client_secret=SecretStr("stage2c-secret-xyz"),
        github_app_slug="raiha-stage2c-test",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(f"k1:{_make_b64_key(29)}"),
        local_storage_dir=str(storage_dir),
        github_sync_max_file_bytes=4096,
        github_sync_max_total_source_bytes=1_000_000,
        github_sync_max_fetch_files=50,
        github_sync_blob_concurrency=2,
        github_sync_secret_scanner_startup_timeout_seconds=10.0,
        github_sync_secret_scanner_timeout_seconds=4.0,
        github_sync_classify_batch_size=batch_size,
    )


@pytest.fixture()
def stage2c_harness(client: TestClient, test_engine, isolated_storage: Path):
    handler = _Stage2C3FakeGitHubHandler()
    settings = _make_settings(isolated_storage)
    storage = _SpyLocalStorage(isolated_storage)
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


def _connect_and_add_repo(client: TestClient, headers: dict[str, str]) -> str:
    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    if client.get("/api/v1/github/connection", headers=headers).json()["connected"] is False:
        raw_state = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
        client.get(
            "/api/v1/github/oauth/callback",
            params={"code": "code-2c", "state": raw_state},
            follow_redirects=False,
        )
    res = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "acme-ai/raiha-2c"},
        headers=headers,
    )
    assert res.status_code == 201
    return res.json()["id"]


def test_classification_only_zero_github_calls_reclassification_concurrency_and_ownership(stage2c_harness):
    client, _, sync_service, session_factory, storage, handler, settings = stage2c_harness

    alice = register_and_login(client, full_name="Alice 2C", email="alice-2c3@example.com")
    bob = register_and_login(client, full_name="Bob 2C", email="bob-2c3@example.com")
    alice_headers = _auth_headers(alice["access_token"])
    bob_headers = _auth_headers(bob["access_token"])
    repo_id = _connect_and_add_repo(client, alice_headers)

    # Requires Stage 2B sources first (cannot classify unsynced or tree_discovery repo)
    pre_cls = client.post(f"/api/v1/github/repositories/{repo_id}/classify", headers=alice_headers)
    assert pre_cls.status_code == 409
    assert "GITHUB_CLASSIFICATION_REQUIRES_SOURCES" in pre_cls.json()["detail"]

    tree_sync = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=alice_headers,
    )
    assert tree_sync.status_code == 202
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )
    assert worker.run_once() is True
    assert client.post(f"/api/v1/github/repositories/{repo_id}/classify", headers=alice_headers).status_code == 409

    # Run default Stage 2B source_retrieval (/sync default unchanged!)
    s2b = client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=alice_headers)
    assert s2b.status_code == 202
    assert s2b.json()["job_scope"] == "source_retrieval"
    assert worker.run_once() is True

    # Before classification: GET /classification returns classified=false
    before_get = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=alice_headers)
    assert before_get.status_code == 200
    assert before_get.json()["classified"] is False

    # Clear GitHub call log & verify classification-only makes ZERO GitHub HTTP requests
    handler.api_calls.clear()
    storage.bounded_read_keys.clear()

    # Concurrent POST /classify requests using per-request DB sessions -> one 202, one 409
    prev_get_db = app.dependency_overrides.get(get_db)

    def _thread_safe_get_db():
        with session_factory() as db_conn:
            yield db_conn

    app.dependency_overrides[get_db] = _thread_safe_get_db
    results_codes: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def _fire_classify():
        barrier.wait(timeout=5.0)
        r = client.post(f"/api/v1/github/repositories/{repo_id}/classify", headers=alice_headers)
        with lock:
            results_codes.append(r.status_code)

    try:
        t1 = threading.Thread(target=_fire_classify)
        t2 = threading.Thread(target=_fire_classify)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
    finally:
        if prev_get_db is not None:
            app.dependency_overrides[get_db] = prev_get_db
        else:
            app.dependency_overrides.pop(get_db, None)

    assert sorted(results_codes) == [202, 409]

    assert worker.run_once() is True
    assert handler.api_calls == []  # ZERO GitHub HTTP calls during source_classification!

    # Verify classification response, accounting, and sanitized privacy
    cls_res = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=alice_headers)
    assert cls_res.status_code == 200
    body = cls_res.json()
    assert body["classified"] is True
    assert body["commit_sha"] == "commit-2c-c1"
    assert body["status"] == "completed"
    assert body["primary_language"] == "Python"
    assert body["byte_metric_basis"] == "sanitized_utf8_bytes"
    assert {f["name"] for f in body["detected_frameworks"]} >= {"FastAPI", "Pydantic"}
    assert "GitHub Actions" in {c["name"] for c in body["detected_ci_infra"]}, body

    reconciled = (
        body["classified_files_count"]
        + body["metadata_only_files_count"]
        + body["deliberately_skipped_count"]
        + body["blocked_or_quarantined_count"]
        + body["failed_or_unclassified_count"]
    )
    assert reconciled == body["total_files_evaluated"] == 7
    assert "ghp_TESTREDACT" not in repr(body)
    assert "sanitized_storage_key" not in repr(body)

    # Progress accounting matches total snapshot files
    status_json = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=alice_headers).json()
    assert status_json["intelligence_level"] == "classified"
    assert status_json["sync_summary"]["tech_stack_detected"] is True
    assert status_json["latest_job"]["progress_completed"] == 7
    assert status_json["latest_job"]["progress_total"] == 7

    # force=false rejects already classified run -> GITHUB_ALREADY_CLASSIFIED
    dup_cls = client.post(f"/api/v1/github/repositories/{repo_id}/classify", headers=alice_headers)
    assert dup_cls.status_code == 409
    assert "GITHUB_ALREADY_CLASSIFIED" in dup_cls.json()["detail"]

    # force=true allows reclassification
    force_cls = client.post(
        f"/api/v1/github/repositories/{repo_id}/classify",
        json={"force": True},
        headers=alice_headers,
    )
    assert force_cls.status_code == 202
    assert worker.run_once() is True

    # Ownership isolation on POST & GET classification APIs
    assert client.post(f"/api/v1/github/repositories/{repo_id}/classify", headers=bob_headers).status_code == 403
    assert client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=bob_headers).status_code == 403


def test_full_pipeline_failure_preservation_and_stale_snapshot_protection(stage2c_harness, monkeypatch):
    client, _, sync_service, session_factory, storage, handler, settings = stage2c_harness

    alice = register_and_login(client, full_name="Alice Pipe", email="alice-pipe@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )

    # 1. full_pipeline classification failure preserves Stage 2B's newly activated snapshot
    cls_svc = sync_service._get_classification_service()
    orig_exec = cls_svc.execute_classification_job

    def _boom_once(**kwargs):
        raise RuntimeError("simulated classifier failure")

    monkeypatch.setattr(cls_svc, "execute_classification_job", _boom_once)
    res_fail = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "full_pipeline"},
        headers=headers,
    )
    assert res_fail.status_code == 202
    assert worker.run_once() is True

    # Even though full_pipeline job failed in Stage 2C, Stage 2B's snapshot & files are preserved!
    status_after_fail = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert status_after_fail["active_sync_id"] is not None
    assert status_after_fail["intelligence_level"] == "sources_redacted"
    assert status_after_fail["sync_status"] == "sources_retrieved"
    assert status_after_fail["latest_job"]["status"] == "failed"

    # Restore classification service & run full_pipeline for C1 cleanly
    monkeypatch.setattr(cls_svc, "execute_classification_job", orig_exec)
    res_ok = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "full_pipeline"},
        headers=headers,
    )
    assert res_ok.status_code == 202
    assert worker.run_once() is True

    cls_c1 = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert cls_c1["classified"] is True
    assert cls_c1["commit_sha"] == "commit-2c-c1"
    c1_sync_id = uuid.UUID(cls_c1["sync_id"])

    # 2. Failed or cancelled reclassification preserves prior active C1 classification
    monkeypatch.setattr(cls_svc, "execute_classification_job", _boom_once)
    client.post(f"/api/v1/github/repositories/{repo_id}/classify", json={"force": True}, headers=headers)
    # Also note execute_classification_job internal exception path preserves snapshot; simulate real failure inside engine
    monkeypatch.setattr(cls_svc, "execute_classification_job", orig_exec)
    with session_factory() as db:
        job_row = db.scalar(select(GitHubSyncJob).where(GitHubSyncJob.status == "queued"))
        assert job_row is not None
    monkeypatch.setattr(cls_svc.engine, "classify_file", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("engine crash")))
    assert worker.run_once() is True

    still_c1 = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert still_c1["classified"] is True
    assert still_c1["sync_id"] == str(c1_sync_id)

    # Restore engine and test user cancellation during reclassification
    monkeypatch.undo()
    # Re-create fresh worker service cleanly without leftover monkeypatch on engine
    cls_svc.engine = cls_svc.engine.__class__(
        classifier_version=settings.github_sync_classifier_version,
        header_max_bytes=settings.github_sync_classify_header_bytes,
        manifest_max_bytes=settings.github_sync_classify_manifest_max_bytes,
    )
    cancel_trig = client.post(
        f"/api/v1/github/repositories/{repo_id}/classify",
        json={"force": True},
        headers=headers,
    )
    assert cancel_trig.status_code == 202
    assert client.post(f"/api/v1/github/repositories/{repo_id}/sync/cancel", headers=headers).status_code == 200
    assert client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()["classified"] is True

    # 3. Sync commit C2 (Stage 2B only) -> GET /classification must NEVER return stale C1 results!
    handler.commit_sha = "commit-2c-c2"
    handler.tree_sha = "tree-2c-c2"
    s2b_c2 = client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    assert s2b_c2.status_code == 202
    assert worker.run_once() is True

    get_c2_unclassified = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert get_c2_unclassified["classified"] is False
    assert get_c2_unclassified["sync_id"] != str(c1_sync_id)

    # 4. Stale snapshot safeguard: if active_sync_id moved to C2 while C1 run is finalizing, C1 cannot activate!
    with session_factory() as db:
        fake_job = GitHubSyncJob(
            repository_id=uuid.UUID(repo_id),
            owner_id=uuid.UUID(alice["user"]["id"]),
            job_scope="source_classification",
            status="processing",
            worker_id="stale-worker",
            attempt_count=1,
            max_attempts=3,
        )
        db.add(fake_job)
        db.commit()
        stale_job_id = fake_job.id

    res_stale = cls_svc.execute_classification_job(
        session_factory=session_factory,
        job_id=stale_job_id,
        worker_id="stale-worker",
        pinned_sync_id=c1_sync_id,
    )
    assert res_stale is not None
    assert res_stale.error_code == "STALE_SNAPSHOT_SUPERSEDED"
    assert client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()["classified"] is False


def test_partial_cannot_replace_completed_crash_resume_and_corrupt_storage_safety(stage2c_harness):
    client, _, sync_service, session_factory, storage, handler, settings = stage2c_harness

    alice = register_and_login(client, full_name="Alice Partial", email="alice-partial@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_add_repo(client, headers)

    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        storage=storage,
        settings=settings,
    )

    # 1. full_pipeline activates Stage 2B and completes Stage 2C cleanly
    assert client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "full_pipeline"},
        headers=headers,
    ).status_code == 202
    assert worker.run_once() is True

    first_cls = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert first_cls["classified"] is True
    assert first_cls["status"] == "completed"
    sync_id = uuid.UUID(first_cls["sync_id"])

    # Corrupt one retrieved file on disk (`tests/test_app.py`) and run force=true reclassification
    with session_factory() as db:
        test_file = db.scalar(
            select(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == sync_id,
                GitHubRepositoryFile.path == "tests/test_app.py",
            )
        )
        assert test_file is not None and test_file.sanitized_storage_key is not None
        corrupt_key = test_file.sanitized_storage_key

        blocked_file = db.scalar(
            select(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == sync_id,
                GitHubRepositoryFile.path == ".env.production",
            )
        )
        assert blocked_file is not None

    storage.open_path(corrupt_key).write_bytes(b"TAMPERED_DATA")
    decoy_blocked_key = storage.save_bytes_atomic("github_repos/decoy/blocked.env", b"SECRET_SHOULD_NOT_READ=1")
    storage.bounded_read_keys.clear()

    with session_factory() as db:
        q_file = GitHubRepositoryFile(
            sync_id=sync_id,
            repository_id=uuid.UUID(repo_id),
            owner_id=uuid.UUID(alice["user"]["id"]),
            commit_sha="commit-2c-c1",
            path="src/quarantined_test.py",
            git_mode="100644",
            blob_sha="b-quar",
            size_bytes=50,
            retrieval_status="failed",
            redaction_status="quarantined",
            sanitized_storage_key=decoy_blocked_key,
            sanitized_sha256=hashlib.sha256(b"SECRET_SHOULD_NOT_READ=1").hexdigest(),
        )
        db.add(q_file)
        db.commit()

    assert client.post(
        f"/api/v1/github/repositories/{repo_id}/classify",
        json={"force": True},
        headers=headers,
    ).status_code == 202
    assert worker.run_once() is True

    # Corrupt, blocked, and quarantined keys were NEVER read via read_bytes_bounded
    assert corrupt_key not in storage.bounded_read_keys
    assert decoy_blocked_key not in storage.bounded_read_keys

    # Partial run CANNOT replace the existing completed active run!
    after_partial = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert after_partial["status"] == "completed"
    assert after_partial["classified"] is True

    with session_factory() as db:
        runs = list(
            db.scalars(
                select(GitHubRepositoryClassificationRun).where(
                    GitHubRepositoryClassificationRun.sync_id == sync_id
                )
            ).all()
        )
        assert sum(1 for r in runs if r.is_active) == 1
        partial_run = next((r for r in runs if not r.is_active and r.status == "partially_completed"), None)
        assert partial_run is not None
        assert partial_run.failed_or_unclassified_count == 1  # only corrupt tests/test_app.py
        assert (
            partial_run.classified_files_count
            + partial_run.metadata_only_files_count
            + partial_run.deliberately_skipped_count
            + partial_run.blocked_or_quarantined_count
            + partial_run.failed_or_unclassified_count
            == 8
        )
        assert partial_run.blocked_or_quarantined_count == 2  # .env.production + src/quarantined_test.py
        assert "MISSING_OR_CORRUPT_SANITIZED_FILE" in partial_run.partial_reasons

    # 2. Simulate crashed classification job with pre-populated staging run + 2 classified files -> lease recovery resumes idempotently!
    with session_factory() as db:
        # Remove active/partial runs so we verify clean partial-or-completed activation on resume
        for r in db.scalars(select(GitHubRepositoryClassificationRun).where(GitHubRepositoryClassificationRun.sync_id == sync_id)).all():
            db.delete(r)
        db.flush()

        staging = GitHubRepositoryClassificationRun(
            sync_id=sync_id,
            repository_id=uuid.UUID(repo_id),
            owner_id=uuid.UUID(alice["user"]["id"]),
            commit_sha="commit-2c-c1",
            classifier_version=settings.github_sync_classifier_version,
            status="staging",
            is_active=False,
            started_at=datetime.now(timezone.utc),
        )
        db.add(staging)
        db.flush()

        files = list(
            db.scalars(
                select(GitHubRepositoryFile)
                .where(GitHubRepositoryFile.sync_id == sync_id)
                .order_by(GitHubRepositoryFile.path.asc())
            ).all()
        )
        # Pre-seed first 2 file classifications as if worker crashed mid-batch
        for f_row in files[:2]:
            db.add(
                GitHubRepositoryFileClassification(
                    classification_run_id=staging.id,
                    file_id=f_row.id,
                    sync_id=sync_id,
                    repository_id=uuid.UUID(repo_id),
                    owner_id=uuid.UUID(alice["user"]["id"]),
                    path=f_row.path,
                    classification_status="blocked_or_quarantined"
                    if f_row.redaction_status == "blocked"
                    else "classified",
                    primary_language=None if f_row.redaction_status == "blocked" else "YAML",
                    file_category="blocked" if f_row.redaction_status == "blocked" else "infrastructure",
                    is_config=True,
                    is_infrastructure=(f_row.redaction_status != "blocked"),
                    detection_method="metadata_only" if f_row.redaction_status == "blocked" else "extension",
                    confidence="high",
                    classifier_version=settings.github_sync_classifier_version,
                )
            )

        crashed_job = GitHubSyncJob(
            repository_id=uuid.UUID(repo_id),
            owner_id=uuid.UUID(alice["user"]["id"]),
            job_scope="source_classification",
            status="processing",
            worker_id="dead-worker",
            attempt_count=1,
            max_attempts=3,
            locked_until=datetime.now(timezone.utc) - timedelta(seconds=60),
            progress_total=8,
            progress_completed=2,
        )
        db.add(crashed_job)
        db.commit()
        crashed_job_id = crashed_job.id
        staging_id = staging.id

    assert worker.run_once() is True

    with session_factory() as db:
        resumed_job = db.get(GitHubSyncJob, crashed_job_id)
        assert resumed_job is not None
        assert resumed_job.status == "completed"
        assert resumed_job.attempt_count == 2
        assert resumed_job.progress_completed == 8
        assert resumed_job.progress_total == 8

        row_count = db.scalar(
            select(func.count(GitHubRepositoryFileClassification.id)).where(
                GitHubRepositoryFileClassification.classification_run_id == staging_id
            )
        )
        assert row_count == 8  # No duplicates on resume!

    resumed_cls = client.get(f"/api/v1/github/repositories/{repo_id}/classification", headers=headers).json()
    assert resumed_cls["classified"] is True
    assert resumed_cls["status"] == "partially_completed"
    assert "MISSING_OR_CORRUPT_SANITIZED_FILE" in resumed_cls["partial_reasons"]
