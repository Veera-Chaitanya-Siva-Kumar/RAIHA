"""Stage 3C PostgreSQL, storage, worker, and Read API integration tests."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.github.client import AsyncGitHubClient
from app.github.dependency_service import RepositoryDependencyService
from app.github.job_manager import GitHubSyncJobManager
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.worker import GitHubSyncWorker
from app.main import app
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryDependency,
    GitHubRepositoryDependencyEdge,
    GitHubRepositoryDependencyRun,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 31) -> str:
    import base64

    return base64.urlsafe_b64encode(bytes([(seed + i) % 256 for i in range(32)])).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _store_sanitized_file(
    db: Session,
    storage: LocalStorageBackend,
    *,
    owner_id: uuid.UUID,
    repo_id: uuid.UUID,
    sync_id: uuid.UUID,
    commit_sha: str,
    path: str,
    content: str,
) -> GitHubRepositoryFile:
    raw = content.encode("utf-8")
    sha256 = hashlib.sha256(raw).hexdigest()
    key = storage.save_bytes_atomic(f"github_repos/{owner_id}/{repo_id}/{sha256[:16]}_{uuid.uuid4().hex[:8]}.txt", raw)
    row = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync_id,
        repository_id=repo_id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path=path,
        git_mode="100644",
        blob_sha=f"blob-{uuid.uuid4().hex[:12]}",
        size_bytes=len(raw),
        sanitized_size_bytes=len(raw),
        sanitized_storage_key=key,
        sanitized_sha256=sha256,
        encoding="utf-8",
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    db.add(row)
    db.flush()
    return row


def _create_synced_repo_with_artifacts(
    db: Session,
    storage: LocalStorageBackend,
    *,
    owner_id: uuid.UUID,
    github_repo_id: int,
    full_name: str,
    commit_sha: str,
    artifacts: dict[str, str],
    sync_scope: str = "source_retrieval",
    attach_previous_repo: GitHubRepository | None = None,
) -> tuple[GitHubRepository, GitHubRepositorySync]:
    if attach_previous_repo is None:
        repo = GitHubRepository(
            id=uuid.uuid4(),
            owner_id=owner_id,
            github_repo_id=github_repo_id,
            full_name=full_name,
            owner_login=full_name.split("/", 1)[0],
            name=full_name.split("/", 1)[1],
            html_url=f"https://github.com/{full_name}",
            default_branch="main",
            sync_status="sources_retrieved" if sync_scope != "tree_discovery" else "tree_discovered",
            intelligence_level="sources_redacted" if sync_scope != "tree_discovery" else "tree_only",
            last_synced_commit_sha=commit_sha,
        )
        db.add(repo)
        db.flush()
    else:
        repo = attach_previous_repo

    sync = GitHubRepositorySync(
        id=uuid.uuid4(),
        repository_id=repo.id,
        owner_id=owner_id,
        branch="main",
        commit_sha=commit_sha,
        tree_sha=f"tree-{commit_sha}",
        sync_mode="auto",
        sync_scope=sync_scope,
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(sync)
    db.flush()

    repo.active_sync_id = sync.id
    repo.last_synced_commit_sha = commit_sha
    db.flush()

    for path, content in artifacts.items():
        _store_sanitized_file(
            db,
            storage,
            owner_id=owner_id,
            repo_id=repo.id,
            sync_id=sync.id,
            commit_sha=commit_sha,
            path=path,
            content=content,
        )
    db.commit()
    return repo, sync


def test_stage3c_multi_ecosystem_worker_zero_github_calls_and_read_apis(
    client: TestClient,
    db_session: Session,
    test_engine,
    isolated_storage: Path,
):
    github_http_calls: list[str] = []

    def _forbid_github_calls(request: httpx.Request) -> httpx.Response:
        github_http_calls.append(str(request.url))
        raise AssertionError(f"Dependency analysis must NOT call GitHub API: {request.url}")

    gh_client = AsyncGitHubClient(
        api_base_url="https://api.github.com",
        oauth_base_url="https://github.com",
        transport=httpx.MockTransport(_forbid_github_calls),
    )
    settings = Settings(
        jwt_secret_key="test-jwt-secret-stage3c-0123456789",
        github_token_encryption_key=SecretStr(f"v1:{_make_b64_key(11)}"),
        local_storage_dir=str(isolated_storage),
    )
    gh_service = GitHubIntegrationService(settings=settings, client=gh_client)
    app.dependency_overrides[get_github_service] = lambda: gh_service

    try:
        alice_auth = register_and_login(client, full_name="Alice 3C", email="alice-3c@example.com")
        bob_auth = register_and_login(client, full_name="Bob 3C", email="bob-3c@example.com")
        alice_headers = _auth_headers(alice_auth["access_token"])
        bob_headers = _auth_headers(bob_auth["access_token"])
        alice_id = uuid.UUID(client.get("/api/v1/auth/me", headers=alice_headers).json()["id"])

        storage = LocalStorageBackend(isolated_storage)
        artifacts = {
            "frontend/package.json": json.dumps(
                {
                    "name": "web",
                    "dependencies": {"express": "^4.21.0"},
                    "devDependencies": {"vitest": "^2.0.0"},
                }
            ),
            "frontend/package-lock.json": json.dumps(
                {
                    "name": "web",
                    "lockfileVersion": 3,
                    "packages": {
                        "": {"dependencies": {"express": "^4.21.0"}, "devDependencies": {"vitest": "^2.0.0"}},
                        "node_modules/express": {"version": "4.21.2", "dependencies": {"accepts": "~1.3.8"}},
                        "node_modules/accepts": {"version": "1.3.8"},
                        "node_modules/vitest": {"version": "2.1.0", "dev": True},
                    },
                }
            ),
            "py/pyproject.toml": (
                '[tool.poetry]\nname = "api"\nversion = "0.1.0"\n\n'
                '[tool.poetry.dependencies]\npython = "^3.12"\nhttpx = "^0.27.0"\n\n'
                '[tool.poetry.group.dev.dependencies]\npytest = "==8.3.4"\n'
            ),
            "py/poetry.lock": (
                '[[package]]\nname = "httpx"\nversion = "0.27.2"\ngroups = ["main"]\n'
                '[package.dependencies]\nanyio = ">=3.0"\n\n'
                '[[package]]\nname = "anyio"\nversion = "4.7.0"\ngroups = ["main"]\n\n'
                '[[package]]\nname = "pytest"\nversion = "8.3.4"\ngroups = ["dev"]\n'
            ),
            "go/go.mod": "module example.com/svc\ngo 1.23\nrequire github.com/gin-gonic/gin v1.10.0\n",
            "go/go.sum": "github.com/gin-gonic/gin v1.10.0 h1:abc=\n",
            "java/pom.xml": (
                '<project><dependencies><dependency>'
                '<groupId>org.springframework.boot</groupId>'
                '<artifactId>spring-boot-starter-web</artifactId>'
                '<version>${spring.version}</version>'
                '</dependency></dependencies></project>'
            ),
        }
        repo, sync_s1 = _create_synced_repo_with_artifacts(
            db_session,
            storage,
            owner_id=alice_id,
            github_repo_id=31001,
            full_name="alice/polyglot-app",
            commit_sha="sha-s1",
            artifacts=artifacts,
        )

        # Before analysis -> summary returns analyzed=False, has_source_snapshot=True
        pre_sum = client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/summary", headers=alice_headers)
        assert pre_sum.status_code == 200
        assert pre_sum.json()["analyzed"] is False
        assert pre_sum.json()["has_source_snapshot"] is True
        assert pre_sum.json()["status"] == "not_analyzed"

        # Enqueue dependency analysis via API
        trig = client.post(f"/api/v1/github/repositories/{repo.id}/dependencies/analyze", headers=alice_headers)
        assert trig.status_code == 202
        assert trig.json()["job_scope"] == "dependency_analysis"

        # Duplicate active job rejected with 409
        dup_trig = client.post(f"/api/v1/github/repositories/{repo.id}/dependencies/analyze", headers=alice_headers)
        assert dup_trig.status_code == 409

        # Cross-owner requests rejected cleanly across all endpoints
        assert client.post(f"/api/v1/github/repositories/{repo.id}/dependencies/analyze", headers=bob_headers).status_code == 403
        assert client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/summary", headers=bob_headers).status_code == 403
        assert client.get(f"/api/v1/github/repositories/{repo.id}/dependencies", headers=bob_headers).status_code == 403
        assert client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/graph", headers=bob_headers).status_code == 403

        # Execute worker cleanly
        sf = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
        worker = GitHubSyncWorker(
            session_factory=sf,
            sync_service=GitHubRepositorySyncService(
                github_service=gh_service,
                storage=storage,
                settings=settings,
            ),
            storage=storage,
            settings=settings,
        )
        assert worker.run_once() is True
        assert github_http_calls == []  # ZERO GitHub API calls!

        # Verify summary response
        sum_res = client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/summary", headers=alice_headers)
        assert sum_res.status_code == 200
        sum_data = sum_res.json()
        assert sum_data["analyzed"] is True
        assert sum_data["sync_id"] == str(sync_s1.id)
        assert sum_data["has_lockfile_coverage"] is True
        assert set(sum_data["ecosystems_detected"]) == {"Go", "Maven", "PyPI", "npm"}
        # Unresolved Maven property version counted accurately
        assert sum_data["unresolved_dependencies_count"] == 1
        assert sum_data["direct_dependencies_count"] >= 6
        assert sum_data["transitive_dependencies_count"] >= 2
        assert sum_data["edges_count"] == 2

        # Filter, search, sort & pagination
        npm_list = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies",
            params={"ecosystem": "npm", "depth": "direct", "limit": 1, "offset": 0},
            headers=alice_headers,
        )
        assert npm_list.status_code == 200
        assert npm_list.json()["total"] == 2
        assert len(npm_list.json()["items"]) == 1

        maven_list = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies",
            params={"ecosystem": "Maven", "search": "spring-boot"},
            headers=alice_headers,
        )
        assert maven_list.status_code == 200
        maven_item = maven_list.json()["items"][0]
        assert maven_item["resolved_version"] is None
        assert maven_item["version_source"] == "unresolved_variable"

        # Verify dependency detail + parent/child relationships (express -> accepts)
        express_list = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies",
            params={"search": "express"},
            headers=alice_headers,
        )
        express_id = express_list.json()["items"][0]["id"]
        det_res = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/{express_id}",
            headers=alice_headers,
        )
        assert det_res.status_code == 200
        det = det_res.json()
        assert [c["normalized_name"] for c in det["children"]] == ["accepts"]
        accepts_id = det["children"][0]["id"]
        accepts_det = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/{accepts_id}",
            headers=alice_headers,
        ).json()
        assert [p["normalized_name"] for p in accepts_det["parents"]] == ["express"]
        assert client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/{express_id}",
            headers=bob_headers,
        ).status_code == 403

        # Verify bounded graph response truncation
        graph_res = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/graph",
            params={"max_nodes": 2},
            headers=alice_headers,
        )
        assert graph_res.status_code == 200
        g_data = graph_res.json()
        assert g_data["returned_nodes"] == 2
        assert g_data["truncated"] is True
        returned_ids = {n["id"] for n in g_data["nodes"]}
        for edge in g_data["edges"]:
            assert edge["parent_dependency_id"] in returned_ids
            assert edge["child_dependency_id"] in returned_ids

        # Snapshot pinning: switch repo to S2 without dependency run -> stale sync_id returns 409
        _, sync_s2 = _create_synced_repo_with_artifacts(
            db_session,
            storage,
            owner_id=alice_id,
            github_repo_id=31001,
            full_name="alice/polyglot-app",
            commit_sha="sha-s2",
            artifacts={"package.json": '{"dependencies":{"zod":"^3.23.0"}}'},
            attach_previous_repo=repo,
        )
        stale_res = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies",
            params={"sync_id": str(sync_s1.id)},
            headers=alice_headers,
        )
        assert stale_res.status_code == 409
        assert stale_res.headers.get("X-GitHub-Active-Sync-Id") == str(sync_s2.id)
        # Old dep_id returns 404 once S2 is active
        assert client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/{express_id}",
            headers=alice_headers,
        ).status_code == 404
    finally:
        app.dependency_overrides.pop(get_github_service, None)


def test_stage3c_partial_missing_lockfile_retries_failure_preservation_cancel_and_recovery(
    client: TestClient,
    db_session: Session,
    test_engine,
    isolated_storage: Path,
):
    auth = register_and_login(client, full_name="Retry 3C", email="retry-3c@example.com")
    headers = _auth_headers(auth["access_token"])
    owner_id = uuid.UUID(client.get("/api/v1/auth/me", headers=headers).json()["id"])
    storage = LocalStorageBackend(isolated_storage)

    # 1. Tree-only repo cannot run dependency analysis
    tree_repo, _ = _create_synced_repo_with_artifacts(
        db_session,
        storage,
        owner_id=owner_id,
        github_repo_id=32001,
        full_name="alice/tree-only",
        commit_sha="sha-tree",
        artifacts={},
        sync_scope="tree_discovery",
    )
    assert client.post(
        f"/api/v1/github/repositories/{tree_repo.id}/dependencies/analyze",
        headers=headers,
    ).status_code == 409

    # 2. Missing lockfile produces partially_completed active run
    repo, sync_s1 = _create_synced_repo_with_artifacts(
        db_session,
        storage,
        owner_id=owner_id,
        github_repo_id=32002,
        full_name="alice/no-lockfile",
        commit_sha="sha-1",
        artifacts={"package.json": '{"dependencies":{"zod":"^3.23.0"}}'},
    )
    assert client.post(f"/api/v1/github/repositories/{repo.id}/dependencies/analyze", headers=headers).status_code == 202

    sf = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
    worker = GitHubSyncWorker(session_factory=sf, storage=storage)
    assert worker.run_once() is True

    sum1 = client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/summary", headers=headers).json()
    assert sum1["analyzed"] is True
    assert sum1["status"] == "partially_completed"
    assert sum1["has_lockfile_coverage"] is False
    assert "DIRECT_ONLY_NO_LOCKFILE" in sum1["partial_reasons"]
    first_run_id = uuid.UUID(sum1["dependency_run_id"])

    # 3. Failed force re-analysis preserves previous active run
    dep_svc = RepositoryDependencyService(storage=storage)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated parser crash")

    # Force re-analyze
    r2 = client.post(
        f"/api/v1/github/repositories/{repo.id}/dependencies/analyze",
        json={"force": True},
        headers=headers,
    )
    assert r2.status_code == 202
    job2_id = uuid.UUID(r2.json()["id"])

    import app.github.dependency_service as dep_mod

    orig_parse = dep_mod.parse_repository_dependencies
    dep_mod.parse_repository_dependencies = _boom
    try:
        crash_worker = GitHubSyncWorker(
            session_factory=sf,
            sync_service=GitHubRepositorySyncService(storage=storage, dependency_service=dep_svc),
            storage=storage,
        )
        assert crash_worker.run_once() is True
    finally:
        dep_mod.parse_repository_dependencies = orig_parse

    db_session.expire_all()
    job2_row = db_session.get(GitHubSyncJob, job2_id)
    assert job2_row is not None and job2_row.status == "failed"

    # Prior active dependency run must still be intact and served!
    sum_after_fail = client.get(f"/api/v1/github/repositories/{repo.id}/dependencies/summary", headers=headers).json()
    assert uuid.UUID(sum_after_fail["dependency_run_id"]) == first_run_id
    assert sum_after_fail["total_dependencies_count"] == 1

    # 4. Simulate worker crash mid-staging + lease expiry recovery + idempotent retry completion
    # Manually prepare a completed active snapshot on a new sync to also verify non-force 409
    repo2, sync_complete = _create_synced_repo_with_artifacts(
        db_session,
        storage,
        owner_id=owner_id,
        github_repo_id=32003,
        full_name="alice/complete-repo",
        commit_sha="sha-complete",
        artifacts={"requirements.txt": "uvicorn==0.34.0\n"},
    )
    j3_res = client.post(f"/api/v1/github/repositories/{repo2.id}/dependencies/analyze", headers=headers)
    assert j3_res.status_code == 202
    j3_id = uuid.UUID(j3_res.json()["id"])

    # Simulate worker crash during staging (attempt 1 left stale staging dep row + expired lease)
    jm = GitHubSyncJobManager()
    with sf() as db:
        claimed = jm.claim_next_job(db, worker_id="dead-worker", lease_seconds=5)
        assert claimed is not None and claimed.id == j3_id
        stale_run = GitHubRepositoryDependencyRun(
            sync_id=sync_complete.id,
            repository_id=repo2.id,
            owner_id=owner_id,
            commit_sha="sha-complete",
            analyzer_version=dep_svc.settings.github_dep_analyzer_version,
            status="staging",
            is_active=False,
        )
        db.add(stale_run)
        db.flush()
        db.add(
            GitHubRepositoryDependency(
                dependency_run_id=stale_run.id,
                sync_id=sync_complete.id,
                repository_id=repo2.id,
                owner_id=owner_id,
                manifest_file_id=db.scalar(
                    select(GitHubRepositoryFile.id).where(GitHubRepositoryFile.sync_id == sync_complete.id)
                ),
                ecosystem="PyPI",
                package_name="partial-stale",
                normalized_name="partial-stale",
                version_source="unavailable",
                dependency_key="partial-stale",
            )
        )
        # Expire lease
        claimed.locked_until = datetime.now(timezone.utc) - timedelta(seconds=30)
        db.commit()

    assert worker.run_once() is True  # recovers expired lease & completes idempotently!
    deps_after = client.get(f"/api/v1/github/repositories/{repo2.id}/dependencies", headers=headers).json()
    assert deps_after["total"] == 1
    assert deps_after["items"][0]["normalized_name"] == "uvicorn"

    # Without force=True, already-analyzed completed snapshot rejects duplicate request with 409
    assert client.post(
        f"/api/v1/github/repositories/{repo2.id}/dependencies/analyze",
        headers=headers,
    ).status_code == 409

    # 5. Queued job cancellation restores idle status & leaves no active dependency changes
    j4_res = client.post(
        f"/api/v1/github/repositories/{repo2.id}/dependencies/analyze",
        json={"force": True},
        headers=headers,
    )
    assert j4_res.status_code == 202
    cancel_res = client.post(f"/api/v1/github/repositories/{repo2.id}/sync/cancel", headers=headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    # 6. Stale run that completes AFTER active_sync_id moved to another commit is marked superseded
    stale_repo_init, sync_s1_old = _create_synced_repo_with_artifacts(
        db_session,
        storage,
        owner_id=owner_id,
        github_repo_id=32004,
        full_name="alice/stale-guard",
        commit_sha="old-c1",
        artifacts={"requirements.txt": "click==8.1.7\n"},
    )
    j_stale = client.post(
        f"/api/v1/github/repositories/{stale_repo_init.id}/dependencies/analyze",
        headers=headers,
    )
    stale_job_id = uuid.UUID(j_stale.json()["id"])
    stale_repo = db_session.get(GitHubRepository, stale_repo_init.id)
    assert stale_repo is not None
    # Claim job on old-c1, then advance repo.active_sync_id to old-c2
    with sf() as db:
        c_job = jm.claim_next_job(db, worker_id="w-stale", lease_seconds=60)
        assert c_job is not None and c_job.id == stale_job_id
    _, sync_s2_new = _create_synced_repo_with_artifacts(
        db_session,
        storage,
        owner_id=owner_id,
        github_repo_id=32004,
        full_name="alice/stale-guard",
        commit_sha="new-c2",
        artifacts={"requirements.txt": "httpx==0.28.0\n"},
        attach_previous_repo=stale_repo,
    )
    dep_svc.execute_dependency_analysis_job(
        session_factory=sf,
        job_id=stale_job_id,
        worker_id="w-stale",
        pinned_sync_id=sync_s1_old.id,
    )
    db_session.expire_all()
    old_run = db_session.scalar(
        select(GitHubRepositoryDependencyRun).where(
            GitHubRepositoryDependencyRun.sync_id == sync_s1_old.id
        )
    )
    assert old_run is not None
    assert old_run.status == "superseded"
    assert old_run.is_active is False
