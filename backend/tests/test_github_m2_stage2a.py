"""Comprehensive Stage 2A tests for RAIHA GitHub Intelligence Repository Synchronization."""

from __future__ import annotations

import asyncio
import base64
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.github.client import AsyncGitHubClient
from app.github.job_manager import GitHubSyncJobManager
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.worker import GitHubSyncWorker
from app.main import app
from app.models.github import (
    GitHubConnection,
    GitHubRepository,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 7) -> str:
    return base64.urlsafe_b64encode(bytes([(seed + i) % 256 for i in range(32)])).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class _SyncFakeGitHubHandler:
    """MockTransport covering Milestone 1 auth + Stage 2A metadata, branches & trees."""

    def __init__(self) -> None:
        self.token_refresh_calls = 0
        self.tree_calls: list[str] = []
        self.default_branch = "main"
        self.description = "Updated enterprise AI core repository"
        self.commit_sha = "1111aaaa2222bbbb3333cccc4444dddd5555eeee"
        self.root_tree_sha = "aaaa1111bbbb2222cccc3333dddd4444eeee5555"
        self.empty_repo = False
        self.rate_limit_once_after_seconds: int | None = None
        self.fail_refresh = False
        self.simulate_401_on_tree = False
        self.simulate_403_revoked = False
        self.slow_tree_delay_seconds = 0.0
        self.truncated_recursive = False
        self.trees_by_sha: dict[str, dict] = {
            "aaaa1111bbbb2222cccc3333dddd4444eeee5555": {
                "sha": "aaaa1111bbbb2222cccc3333dddd4444eeee5555",
                "truncated": False,
                "tree": [
                    {"path": "README.md", "mode": "100644", "type": "blob", "sha": "b1", "size": 120},
                    {"path": "src", "mode": "040000", "type": "tree", "sha": "tree-src"},
                    {"path": "src/main.py", "mode": "100644", "type": "blob", "sha": "b2", "size": 500},
                    {"path": "src/app.py", "mode": "100644", "type": "blob", "sha": "b3", "size": 420},
                    {"path": "node_modules", "mode": "040000", "type": "tree", "sha": "tree-nm"},
                    {"path": "node_modules/pkg/index.js", "mode": "100644", "type": "blob", "sha": "b4", "size": 999},
                    {"path": "latest-link", "mode": "120000", "type": "blob", "sha": "b5", "size": 12},
                    {"path": "vendor-sub", "mode": "160000", "type": "commit", "sha": "sub1"},
                ],
            },
            "tree-src": {
                "sha": "tree-src",
                "truncated": False,
                "tree": [
                    {"path": "main.py", "mode": "100644", "type": "blob", "sha": "b2", "size": 500},
                    {"path": "app.py", "mode": "100644", "type": "blob", "sha": "b3", "size": 420},
                ],
            },
            "tree-nm": {
                "sha": "tree-nm",
                "truncated": False,
                "tree": [
                    {"path": "index.js", "mode": "100644", "type": "blob", "sha": "b4", "size": 999},
                ],
            },
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path == "/login/oauth/access_token":
            body_text = request.content.decode("utf-8")
            parsed = {k: v[0] for k, v in parse_qs(body_text).items()}
            if parsed.get("grant_type") == "refresh_token":
                self.token_refresh_calls += 1
                if self.fail_refresh:
                    return httpx.Response(200, json={"error": "bad_refresh_token"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": f"ghu_refreshed_{self.token_refresh_calls}",
                        "refresh_token": f"ghr_refreshed_{self.token_refresh_calls}",
                        "expires_in": 28800,
                        "refresh_token_expires_in": 15811200,
                        "token_type": "bearer",
                        "scope": "",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "ghu_initial_sync_token",
                    "refresh_token": "ghr_initial_sync_refresh",
                    "expires_in": 28800,
                    "refresh_token_expires_in": 15811200,
                    "token_type": "bearer",
                    "scope": "",
                },
            )

        if path == "/user":
            return httpx.Response(200, json={"id": 4242, "login": "octo-architect"})

        if path == "/user/installations":
            return httpx.Response(
                200,
                json={
                    "installations": [
                        {
                            "id": 77701,
                            "repository_selection": "selected",
                            "permissions": {"metadata": "read", "contents": "read"},
                        }
                    ]
                },
            )

        if path == "/repos/acme-ai/raiha-core":
            return httpx.Response(
                200,
                json={
                    "id": 1001,
                    "full_name": "acme-ai/raiha-core",
                    "name": "raiha-core",
                    "owner": {"login": "acme-ai"},
                    "description": self.description,
                    "html_url": "https://github.com/acme-ai/raiha-core",
                    "default_branch": self.default_branch,
                    "private": True,
                    "language": "Python",
                    "visibility": "private",
                },
            )

        if path.startswith("/repos/acme-ai/raiha-core/branches/"):
            if self.empty_repo:
                return httpx.Response(409, json={"message": "Git Repository is empty."})
            if self.simulate_403_revoked:
                return httpx.Response(403, json={"message": "Resource not accessible by integration"})
            return httpx.Response(
                200,
                json={
                    "name": self.default_branch,
                    "commit": {
                        "sha": self.commit_sha,
                        "commit": {"tree": {"sha": self.root_tree_sha}},
                    },
                },
            )

        if "/git/trees/" in path:
            if self.slow_tree_delay_seconds > 0:
                time.sleep(self.slow_tree_delay_seconds)
            if self.rate_limit_once_after_seconds is not None:
                wait = self.rate_limit_once_after_seconds
                self.rate_limit_once_after_seconds = None
                return httpx.Response(
                    429,
                    headers={"Retry-After": str(wait)},
                    json={"message": "API rate limit exceeded"},
                )
            if self.simulate_401_on_tree:
                return httpx.Response(401, json={"message": "Bad credentials"})

            sha = path.rsplit("/git/trees/", 1)[-1]
            self.tree_calls.append(f"{sha}?recursive={request.url.params.get('recursive', '0')}")
            if request.url.params.get("recursive") == "1" and self.truncated_recursive:
                return httpx.Response(
                    200,
                    json={"sha": sha, "truncated": True, "tree": []},
                )
            payload = self.trees_by_sha.get(sha)
            if payload is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json=payload)

        return httpx.Response(404, json={"message": f"Unhandled mock path: {path}"})


def _make_settings(*, max_entries: int = 10_000, max_requests: int = 50) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-stage2a-key-999",
        github_app_client_id="Iv1.stage2atest",
        github_app_client_secret=SecretStr("stage2a-secret-xyz"),
        github_app_slug="raiha-stage2a-test",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(f"k1:{_make_b64_key(15)}"),
        github_sync_max_tree_entries=max_entries,
        github_sync_max_tree_requests=max_requests,
    )


@pytest.fixture()
def stage2a_harness(client: TestClient, test_engine):
    handler = _SyncFakeGitHubHandler()
    settings = _make_settings()
    async_client = AsyncGitHubClient(
        api_base_url=settings.github_api_base_url,
        oauth_base_url=settings.github_oauth_base_url,
        transport=httpx.MockTransport(handler),
    )
    gh_service = GitHubIntegrationService(settings=settings, client=async_client)
    sync_service = GitHubRepositorySyncService(
        github_service=gh_service,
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
    yield client, gh_service, sync_service, session_factory, handler, settings
    app.dependency_overrides.pop(get_github_service, None)


def _connect_and_register(client: TestClient, headers: dict[str, str]) -> str:
    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    assert start_res.status_code == 200
    raw_state = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
    cb_res = client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "oauth-code", "state": raw_state},
        follow_redirects=False,
    )
    assert cb_res.status_code == 302
    reg_res = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "acme-ai/raiha-core"},
        headers=headers,
    )
    assert reg_res.status_code == 201
    return reg_res.json()["id"]


# ---------------------------------------------------------------------------
# 1. Stage 2A E2E Tree Discovery, Metadata Refresh, Duplicate Guard & Scope
# ---------------------------------------------------------------------------


def test_stage2a_tree_discovery_worker_and_endpoints(stage2a_harness, test_engine, db_session):
    client, _, sync_service, session_factory, handler, settings = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-2a@example.com")
    bob = register_and_login(client, full_name="Bob", email="bob-2a@example.com")
    alice_h = _auth_headers(alice["access_token"])
    bob_h = _auth_headers(bob["access_token"])

    repo_id = _connect_and_register(client, alice_h)

    # Explicit Stage 2A scope creates 0 file-inventory rows
    assert (
        db_session.scalar(select(func.count(GitHubRepositoryFile.id))) == 0
    )

    # Initial sync status
    st0 = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=alice_h)
    assert st0.status_code == 200
    assert st0.json()["sync_status"] == "not_synced"
    assert st0.json()["intelligence_level"] == "none"

    # Enqueue explicit Stage 2A tree_discovery sync
    sync_res = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=alice_h,
    )
    assert sync_res.status_code == 202
    assert sync_res.json()["status"] == "queued"
    assert sync_res.json()["job_scope"] == "tree_discovery"

    # Duplicate active sync returns 409 Conflict
    dup_res = client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=alice_h)
    assert dup_res.status_code == 409

    # Dedicated GitHubSyncWorker executes job (update remote branch name first to test refresh)
    handler.default_branch = "develop"
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
    )
    assert worker.run_once() is True
    assert worker.run_once() is False

    # Detail + sync-status reflect tree_discovered and tree_only (never full index)
    detail = client.get(f"/api/v1/github/repositories/{repo_id}", headers=alice_h).json()
    assert detail["default_branch"] == "develop"
    assert detail["sync_status"] == "tree_discovered"
    assert detail["intelligence_level"] == "tree_only"
    assert detail["last_synced_commit_sha"] == handler.commit_sha

    st1 = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=alice_h).json()
    assert st1["sync_status"] == "tree_discovered"
    assert st1["intelligence_level"] == "tree_only"
    assert st1["active_job"] is None
    assert st1["latest_job"]["status"] == "completed"
    assert st1["sync_summary"]["files_indexed"] is False
    assert st1["sync_summary"]["tech_stack_detected"] is False
    assert st1["sync_summary"]["source_retrieved"] is False
    assert st1["sync_summary"]["blobs_discovered"] == 3  # README.md, main.py, app.py (node_modules excluded)
    assert st1["sync_summary"]["symlinks_detected"] == 1
    assert st1["sync_summary"]["submodules_detected"] == 1
    assert st1["sync_summary"]["excluded_entries"] == 2  # node_modules dir + pkg/index.js
    assert db_session.scalar(select(func.count(GitHubRepositoryFile.id))) == 0

    # History endpoint returns single immutable checkpoint
    hist = client.get(f"/api/v1/github/repositories/{repo_id}/sync-history", headers=alice_h).json()
    assert hist["total"] == 1
    assert hist["items"][0]["files_indexed"] is False
    assert hist["items"][0]["sync_scope"] == "tree_discovery"
    assert hist["items"][0]["commit_sha"] == handler.commit_sha

    # Cross-user isolation on every Stage 2A endpoint -> 403 / 404
    for method, url in (
        ("GET", f"/api/v1/github/repositories/{repo_id}"),
        ("POST", f"/api/v1/github/repositories/{repo_id}/sync"),
        ("POST", f"/api/v1/github/repositories/{repo_id}/sync/cancel"),
        ("GET", f"/api/v1/github/repositories/{repo_id}/sync-status"),
        ("GET", f"/api/v1/github/repositories/{repo_id}/sync-history"),
    ):
        r = client.request(method, url, headers=bob_h)
        assert r.status_code == 403

    missing_id = uuid.uuid4()
    assert (
        client.get(f"/api/v1/github/repositories/{missing_id}/sync-status", headers=alice_h).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# 2. Queue Concurrency (SKIP LOCKED), Lease Recovery & Retry Exhaustion
# ---------------------------------------------------------------------------


def test_queue_skip_locked_and_lease_recovery_idempotency(stage2a_harness):
    client, _, sync_service, session_factory, _, settings = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-lease@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_register(client, headers)

    sync_res = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    job_id = uuid.UUID(sync_res.json()["id"])

    manager = GitHubSyncJobManager()
    # Worker A claims job; Worker B cannot claim concurrently
    with session_factory() as db_a:
        claimed_a = manager.claim_next_job(db_a, worker_id="worker-a", lease_seconds=60)
        assert claimed_a is not None
        assert claimed_a.attempt_count == 1
    with session_factory() as db_b:
        assert manager.claim_next_job(db_b, worker_id="worker-b", lease_seconds=60) is None

    # Simulate worker-a crash (expired lease) before finalization -> ZERO history rows created
    with session_factory() as db:
        job = db.get(GitHubSyncJob, job_id)
        job.locked_until = datetime.now(timezone.utc) - timedelta(seconds=10)
        db.commit()

    # Worker B recovers lease and executes cleanly
    worker_b = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
        worker_id="worker-b",
    )
    assert worker_b.run_once() is True

    with session_factory() as db:
        job = db.get(GitHubSyncJob, job_id)
        assert job.status == "completed"
        assert job.attempt_count == 2
        syncs = db.scalars(select(GitHubRepositorySync)).all()
        assert len(syncs) == 1

    # Lease expiration when attempts exhausted -> terminal failed (MAX_RETRIES_EXCEEDED)
    sync_res_2 = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    job_id_2 = uuid.UUID(sync_res_2.json()["id"])
    with session_factory() as db:
        claimed = manager.claim_next_job(db, worker_id="worker-dead", lease_seconds=60)
        assert claimed is not None
        claimed.attempt_count = claimed.max_attempts
        claimed.locked_until = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()

    with session_factory() as db:
        assert manager.recover_expired_jobs(db) == 1
        failed_job = db.get(GitHubSyncJob, job_id_2)
        assert failed_job.status == "failed"
        assert failed_job.error_code == "MAX_RETRIES_EXCEEDED"


# ---------------------------------------------------------------------------
# 3. Truncated Recursive Tree (BFS Fallback) & Empty Repo Handling
# ---------------------------------------------------------------------------


def test_bfs_truncated_fallback_and_empty_repo(stage2a_harness):
    client, gh_service, _, session_factory, handler, _ = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-bfs@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_register(client, headers)

    # Cap max_requests=1 so BFS on truncated tree stops at partial cap
    limited_settings = _make_settings(max_entries=100, max_requests=1)
    limited_sync_service = GitHubRepositorySyncService(
        github_service=gh_service,
        settings=limited_settings,
    )
    handler.truncated_recursive = True

    client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=limited_sync_service,
        settings=limited_settings,
    )
    assert worker.run_once() is True

    st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st["sync_status"] == "failed"
    assert st["latest_job"]["status"] == "failed"
    assert st["latest_job"]["error_code"] == "GIT_TREE_TRUNCATED"

    hist = client.get(f"/api/v1/github/repositories/{repo_id}/sync-history", headers=headers).json()
    assert hist["items"][0]["status"] == "failed"
    assert hist["items"][0]["tree_truncated"] is True
    assert hist["items"][0]["truncation_strategy"] == "bfs_fallback"
    assert hist["items"][0]["partial_reasons"] == ["GIT_TREE_TRUNCATED"]

    # Empty repository resolves cleanly without failing
    handler.truncated_recursive = False
    handler.empty_repo = True
    client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    assert worker.run_once() is True

    st2 = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st2["sync_status"] == "tree_discovered"
    assert st2["sync_summary"]["truncation_strategy"] == "empty_repo"
    assert st2["sync_summary"]["blobs_discovered"] == 0


# ---------------------------------------------------------------------------
# 4. Cancellation vs Worker Graceful Shutdown Separation
# ---------------------------------------------------------------------------


def test_user_cancellation_and_worker_shutdown_separation(stage2a_harness):
    client, _, sync_service, session_factory, handler, settings = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-cancel@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_register(client, headers)

    # Queued cancel succeeds immediately; repeating returns 409
    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    c1 = client.post(f"/api/v1/github/repositories/{repo_id}/sync/cancel", headers=headers)
    assert c1.status_code == 200
    assert c1.json()["status"] == "cancelled"
    assert (
        client.post(f"/api/v1/github/repositories/{repo_id}/sync/cancel", headers=headers).status_code
        == 409
    )

    # Worker shutdown stops worker loop WITHOUT cancelling queued jobs
    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    stopped_worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
    )
    stopped_worker.request_shutdown()
    assert stopped_worker.run_once() is False
    st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st["sync_status"] == "queued"

    # Running job cancellation via background thread aborting checkpoint before commit
    handler.slow_tree_delay_seconds = 0.25
    running_worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
    )
    t = threading.Thread(target=running_worker.run_once, daemon=True)
    t.start()
    time.sleep(0.08)
    cancel_live = client.post(f"/api/v1/github/repositories/{repo_id}/sync/cancel", headers=headers)
    assert cancel_live.status_code == 200
    assert cancel_live.json()["cancel_requested"] is True
    t.join(timeout=5.0)

    st_after = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st_after["latest_job"]["status"] == "cancelled"
    assert st_after["sync_status"] == "not_synced"
    assert st_after["last_synced_commit_sha"] is None


# ---------------------------------------------------------------------------
# 5. Concurrent Token Refresh Serialization & Rate-Limit / Permanent Auth Guards
# ---------------------------------------------------------------------------


def test_concurrent_token_refresh_serialization_and_error_policies(stage2a_harness):
    client, gh_service, sync_service, session_factory, handler, settings = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-tok@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_register(client, headers)

    # Expire access token and trigger 2 concurrent run_with_token_session_factory calls
    with session_factory() as db:
        conn = db.scalar(select(GitHubConnection))
        conn.token_expires_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        owner_id = conn.user_id
        db.commit()

    async def _dual_calls():
        return await asyncio.gather(
            gh_service.run_with_token_session_factory(
                session_factory,
                owner_id,
                lambda token: asyncio.sleep(0, result=token),
            ),
            gh_service.run_with_token_session_factory(
                session_factory,
                owner_id,
                lambda token: asyncio.sleep(0, result=token),
            ),
        )

    tok_a, tok_b = asyncio.run(_dual_calls())
    # Serialized FOR UPDATE + post-lock double-check means ONLY ONE GitHub refresh occurred!
    assert handler.token_refresh_calls == 1
    assert tok_a == tok_b == "ghu_refreshed_1"

    # Rate limit 429 schedules transient retry with Retry-After respect
    handler.rate_limit_once_after_seconds = 30
    client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
    )
    assert worker.run_once() is True
    with session_factory() as db:
        job = db.scalar(select(GitHubSyncJob).order_by(GitHubSyncJob.created_at.desc()))
        assert job.status == "queued"
        assert job.error_code == "GITHUB_RATE_LIMITED"
        assert job.next_retry_at > datetime.now(timezone.utc) + timedelta(seconds=20)
        # Fast-forward retry window so worker picks it up cleanly
        job.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    assert worker.run_once() is True
    st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st["sync_status"] == "tree_discovered"

    # Permanent 401 + rejected refresh token fails immediately without retrying endlessly
    handler.simulate_401_on_tree = True
    handler.fail_refresh = True
    client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers)
    assert worker.run_once() is True

    st_auth_fail = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st_auth_fail["sync_status"] == "requires_resync"
    assert st_auth_fail["latest_job"]["status"] == "failed"
    assert st_auth_fail["latest_job"]["attempt_count"] == 1
    assert st_auth_fail["latest_job"]["error_code"] == "GITHUB_RECONNECT_REQUIRED"

    # Attempting new sync while reconnect_required returns 401; after disconnect returns 409
    assert client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers).status_code == 401
    client.delete("/api/v1/github/connection", headers=headers)
    assert client.post(f"/api/v1/github/repositories/{repo_id}/sync", headers=headers).status_code == 409


def test_worker_run_forever_lease_renewal_and_permission_revocation(stage2a_harness):
    client, _, sync_service, session_factory, handler, settings = stage2a_harness
    alice = register_and_login(client, full_name="Alice", email="alice-perm@example.com")
    headers = _auth_headers(alice["access_token"])
    repo_id = _connect_and_register(client, headers)

    # Verify renew_lease updates locked_until and returns cancel flag
    sync_res = client.post(
        f"/api/v1/github/repositories/{repo_id}/sync",
        json={"scope": "tree_discovery"},
        headers=headers,
    )
    job_id = uuid.UUID(sync_res.json()["id"])
    manager = GitHubSyncJobManager()
    with session_factory() as db:
        claimed = manager.claim_next_job(db, worker_id="hb-worker", lease_seconds=30)
        old_lock = claimed.locked_until
        renewed, cancelled = manager.renew_lease(
            db, job_id=job_id, worker_id="hb-worker", lease_seconds=300
        )
        assert renewed is True
        assert cancelled is False
        refreshed = db.get(GitHubSyncJob, job_id)
        assert refreshed.locked_until > old_lock
        # Release back to queued for run_forever test
        refreshed.status = "queued"
        refreshed.worker_id = None
        refreshed.locked_until = None
        db.commit()

    # Permanent 403 revoked installation stops immediately and marks repository inaccessible
    handler.simulate_403_revoked = True
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_service,
        settings=settings,
        poll_interval_seconds=0.05,
    )
    thread = threading.Thread(target=worker.run_forever, daemon=True)
    thread.start()
    deadline = time.time() + 5.0
    while time.time() < deadline:
        st = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
        if st["sync_status"] == "requires_resync":
            break
        time.sleep(0.05)
    worker.request_shutdown()
    thread.join(timeout=2.0)

    assert not thread.is_alive()
    st_final = client.get(f"/api/v1/github/repositories/{repo_id}/sync-status", headers=headers).json()
    assert st_final["sync_status"] == "requires_resync"
    assert st_final["is_accessible"] is False
    assert st_final["latest_job"]["status"] == "failed"
    assert st_final["latest_job"]["error_code"] == "GITHUB_FORBIDDEN"

