"""Stage 3A tests: bounded lockfile retrieval, secret redaction, and dependency DB foundation."""

from __future__ import annotations

import base64
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.core.security import hash_password
from app.github.classifier.category_detector import categorize_file
from app.github.classifier.engine import RepositoryClassificationEngine
from app.github.classifier.models import ClassifiableFileInput
from app.github.client import AsyncGitHubClient, GitHubTreeEntry
from app.github.eligibility import (
    SUPPORTED_LOCKFILE_NAMES,
    evaluate_pre_fetch_eligibility,
)
from app.github.job_manager import GitHubSyncJobManager
from app.github.secret_scanner import IsolatedSecretScannerExecutor
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.vault import GitHubTokenVault
from app.github.worker import GitHubSyncWorker
from app.main import app
from app.models.github import (
    GitHubConnection,
    GitHubRepository,
    GitHubRepositoryDependency,
    GitHubRepositoryDependencyEdge,
    GitHubRepositoryDependencyRun,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.models.user import User
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 23) -> str:
    return base64.urlsafe_b64encode(bytes([(seed + i) % 256 for i in range(32)])).decode("ascii")


def _b64_blob_json(raw_bytes: bytes, sha: str) -> dict:
    return {
        "sha": sha,
        "size": len(raw_bytes),
        "encoding": "base64",
        "content": base64.b64encode(raw_bytes).decode("ascii"),
    }


def _hanging_scan_worker(conn, _max_line_length: int) -> None:
    conn.send({"ready": True})
    conn.recv()
    time.sleep(30.0)


def _create_user(db: Session, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        full_name="Stage 3A Test User",
        email=email,
        hashed_password=hash_password("RaihaSecure123!"),
        role="member",
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _create_repo_snapshot_and_files(
    db: Session,
    *,
    owner_id: uuid.UUID,
    github_repo_id: int,
    full_name: str,
    commit_sha: str,
) -> tuple[GitHubRepository, GitHubRepositorySync, GitHubRepositoryFile, GitHubRepositoryFile]:
    repo = GitHubRepository(
        id=uuid.uuid4(),
        owner_id=owner_id,
        github_repo_id=github_repo_id,
        full_name=full_name,
        owner_login=full_name.split("/", 1)[0],
        name=full_name.split("/", 1)[1],
        html_url=f"https://github.com/{full_name}",
        default_branch="main",
        sync_status="sources_retrieved",
        intelligence_level="sources_redacted",
    )
    db.add(repo)
    db.flush()

    sync = GitHubRepositorySync(
        id=uuid.uuid4(),
        repository_id=repo.id,
        owner_id=owner_id,
        branch="main",
        commit_sha=commit_sha,
        tree_sha=f"tree-{commit_sha}",
        sync_mode="auto",
        sync_scope="source_retrieval",
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(sync)
    db.flush()
    repo.active_sync_id = sync.id
    db.flush()

    manifest = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path="package.json",
        git_mode="100644",
        blob_sha=f"blob-manifest-{commit_sha}",
        size_bytes=200,
        sanitized_size_bytes=200,
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    lockfile = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path="package-lock.json",
        git_mode="100644",
        blob_sha=f"blob-lock-{commit_sha}",
        size_bytes=2048,
        sanitized_size_bytes=2048,
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    db.add_all([manifest, lockfile])
    db.flush()
    return repo, sync, manifest, lockfile


def test_supported_lockfiles_eligibility_limits_and_security_policies():
    expected = {
        "package-lock.json",
        "poetry.lock",
        "uv.lock",
        "pipfile.lock",
        "cargo.lock",
        "composer.lock",
        "go.sum",
        "gradle.lockfile",
        "packages.lock.json",
    }
    assert SUPPORTED_LOCKFILE_NAMES == expected

    # Case-insensitive matching across nested paths + separate higher lockfile size cap
    for raw_path in (
        "frontend/package-lock.json",
        "services/api/poetry.lock",
        "uv.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "composer.lock",
        "go.sum",
        "gradle.lockfile",
        "src/App/packages.lock.json",
    ):
        decision = evaluate_pre_fetch_eligibility(
            GitHubTreeEntry(
                path=raw_path,
                mode="100644",
                entry_type="blob",
                sha="sha1",
                size=400_000,  # > 262_144 source cap, <= 1_048_576 lockfile cap
            ),
            max_file_bytes=262_144,
            retrieve_lockfiles=True,
            max_lockfile_bytes=1_048_576,
        )
        assert decision.eligible is True
        assert decision.is_lockfile is True
        assert decision.priority_tier == 0
        assert decision.max_bytes == 1_048_576

    # Oversized lockfile (> max_lockfile_bytes) explicitly skipped with skip_reason="oversize"
    oversize = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(
            path="package-lock.json",
            mode="100644",
            entry_type="blob",
            sha="sha2",
            size=1_500_000,
        ),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert oversize.eligible is False
    assert oversize.is_lockfile is True
    assert oversize.skip_reason == "oversize"

    # Toggle off skips supported lockfiles with skip_reason="lock_file"
    disabled = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(
            path="Cargo.lock",
            mode="100644",
            entry_type="blob",
            sha="sha3",
            size=10_000,
        ),
        max_file_bytes=262_144,
        retrieve_lockfiles=False,
        max_lockfile_bytes=1_048_576,
    )
    assert disabled.eligible is False
    assert disabled.skip_reason == "lock_file"

    # Security boundaries remain strictly enforced: symlinks, excluded dirs, traversal, .env
    symlink_lock = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="package-lock.json", mode="120000", entry_type="blob", sha="s4", size=50),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert symlink_lock.eligible is False and symlink_lock.skip_reason == "symlink"

    node_mod_lock = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="node_modules/pkg/package-lock.json", mode="100644", entry_type="blob", sha="s5", size=50),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert node_mod_lock.eligible is False and node_mod_lock.skip_reason == "excluded_dir"

    traversal_lock = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path="../package-lock.json", mode="100644", entry_type="blob", sha="s6", size=50),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert traversal_lock.eligible is False and traversal_lock.skip_reason == "invalid_path"

    env_file = evaluate_pre_fetch_eligibility(
        GitHubTreeEntry(path=".env", mode="100644", entry_type="blob", sha="s7", size=50),
        max_file_bytes=262_144,
        retrieve_lockfiles=True,
        max_lockfile_bytes=1_048_576,
    )
    assert env_file.eligible is False and env_file.skip_reason == "sensitive_file_policy"


def test_retrieved_lockfiles_classified_as_generated_build_not_primary_language(tmp_path: Path):
    storage = LocalStorageBackend(tmp_path / "storage")
    for name in ("gradle.lockfile", "packages.lock.json", "package-lock.json"):
        cat = categorize_file(name, primary_language="JSON")
        assert cat.file_category == "build"
        assert cat.is_build is True
        assert cat.is_generated is True

    raw_src = b"export const ok = true;\n"
    raw_lock = b'{"name": "demo", "lockfileVersion": 3, "packages": {}}\n' + (b" " * 4096)
    src_sha = __import__("hashlib").sha256(raw_src).hexdigest()
    lock_sha = __import__("hashlib").sha256(raw_lock).hexdigest()
    src_key = storage.save_bytes_atomic("github_repos/src.ts", raw_src)
    lock_key = storage.save_bytes_atomic("github_repos/lock.json", raw_lock)

    engine = RepositoryClassificationEngine()
    summary = engine.classify_snapshot(
        [
            ClassifiableFileInput(
                file_id=uuid.uuid4(),
                path="src/index.ts",
                git_mode="100644",
                size_bytes=len(raw_src),
                sanitized_size_bytes=len(raw_src),
                is_binary=False,
                is_symlink=False,
                is_submodule=False,
                encoding="utf-8",
                retrieval_status="retrieved",
                redaction_status="clean",
                skip_reason=None,
                sanitized_storage_key=src_key,
                sanitized_sha256=src_sha,
            ),
            ClassifiableFileInput(
                file_id=uuid.uuid4(),
                path="package-lock.json",
                git_mode="100644",
                size_bytes=len(raw_lock),
                sanitized_size_bytes=len(raw_lock),
                is_binary=False,
                is_symlink=False,
                is_submodule=False,
                encoding="utf-8",
                retrieval_status="retrieved",
                redaction_status="clean",
                skip_reason=None,
                sanitized_storage_key=lock_key,
                sanitized_sha256=lock_sha,
            ),
        ],
        storage=storage,
    )
    assert summary.primary_language == "TypeScript"
    assert summary.sanitized_bytes_classified == len(raw_src)


def test_stage3a_worker_retrieves_redacts_and_quarantines_lockfiles(
    client: TestClient,
    db_session: Session,
    test_engine,
    isolated_storage: Path,
):
    secret_token = "ghp_LockfileSecretToken1234567890abcdef1234"
    lock_with_secret = (
        '{\n  "name": "demo",\n  "lockfileVersion": 3,\n'
        f'  "resolved": "https://{secret_token}@github.com/org/private.git"\n'
        "}\n"
    ).encode("utf-8")
    # Pad beyond source limit (1024 bytes) while inside lockfile limit (5000 bytes)
    padded_lock = lock_with_secret + (b" " * 1400)
    oversize_lock = b'{"name": "too-big"}\n' + (b" " * 6000)

    def _handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/repos/acme/lock-demo":
            return httpx.Response(
                200,
                json={
                    "id": 9091,
                    "full_name": "acme/lock-demo",
                    "name": "lock-demo",
                    "owner": {"login": "acme"},
                    "html_url": "https://github.com/acme/lock-demo",
                    "default_branch": "main",
                    "private": False,
                    "language": "TypeScript",
                    "visibility": "public",
                },
            )
        if p == "/repos/acme/lock-demo/branches/main":
            return httpx.Response(
                200,
                json={"name": "main", "commit": {"sha": "commit-3a", "commit": {"tree": {"sha": "tree-3a"}}}},
            )
        if p == "/repos/acme/lock-demo/git/trees/tree-3a":
            return httpx.Response(
                200,
                json={
                    "sha": "tree-3a",
                    "truncated": False,
                    "tree": [
                        {"path": "package.json", "mode": "100644", "type": "blob", "sha": "b_pkg", "size": 45},
                        {"path": "package-lock.json", "mode": "100644", "type": "blob", "sha": "b_lock", "size": len(padded_lock)},
                        {"path": "services/poetry.lock", "mode": "100644", "type": "blob", "sha": "b_big", "size": len(oversize_lock)},
                    ],
                },
            )
        if p == "/repos/acme/lock-demo/git/blobs/b_pkg":
            return httpx.Response(200, json=_b64_blob_json(b'{"name":"demo","version":"1.0.0"}', "b_pkg"))
        if p == "/repos/acme/lock-demo/git/blobs/b_lock":
            return httpx.Response(200, json=_b64_blob_json(padded_lock, "b_lock"))
        return httpx.Response(404, json={"message": "Not found"})

    settings = Settings(
        jwt_secret_key="test-jwt-secret-stage3a-0123456789",
        github_token_encryption_key=SecretStr(f"v1:{_make_b64_key(41)}"),
        github_sync_max_file_bytes=1024,
        github_sync_retrieve_lockfiles=True,
        github_sync_max_lockfile_bytes=5000,
        github_sync_max_total_source_bytes=100_000,
        github_sync_blob_concurrency=2,
        local_storage_dir=str(isolated_storage),
    )
    gh_client = AsyncGitHubClient(
        api_base_url="https://api.github.com",
        oauth_base_url="https://github.com",
        transport=httpx.MockTransport(_handler),
    )
    gh_service = GitHubIntegrationService(settings=settings, client=gh_client)
    app.dependency_overrides[get_github_service] = lambda: gh_service
    try:
        auth_data = register_and_login(
            client,
            full_name="Stage 3A User",
            email="stage3a-sync@example.com",
        )
        headers = {"Authorization": f"Bearer {auth_data['access_token']}"}
        me = client.get("/api/v1/auth/me", headers=headers).json()
        owner_id = uuid.UUID(me["id"])
        assert settings.github_token_encryption_key is not None
        vault = GitHubTokenVault(settings.github_token_encryption_key.get_secret_value())

        db_session.add(
            GitHubConnection(
                user_id=owner_id,
                github_user_id=777,
                github_username="acme",
                encrypted_access_token=vault.encrypt("ghu_test_token", user_id=owner_id, purpose="github_access_token"),
                token_expires_at=datetime(2099, 1, 1, tzinfo=timezone.utc),
            )
        )
        db_session.commit()

        repo_res = client.post("/api/v1/github/repositories", json={"full_name": "acme/lock-demo"}, headers=headers)
        assert repo_res.status_code == 201
        repo_id = uuid.UUID(repo_res.json()["id"])

        sync_res = client.post(
            f"/api/v1/github/repositories/{repo_id}/sync",
            json={"mode": "auto", "scope": "source_retrieval"},
            headers=headers,
        )
        assert sync_res.status_code == 202

        sf = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
        storage = LocalStorageBackend(isolated_storage)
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
        db_session.expire_all()

        repo_row = db_session.get(GitHubRepository, repo_id)
        assert repo_row is not None and repo_row.active_sync_id is not None

        files_by_path = {
            row.path: row
            for row in db_session.scalars(
                select(GitHubRepositoryFile).where(GitHubRepositoryFile.sync_id == repo_row.active_sync_id)
            ).all()
        }
        # package-lock.json exceeded 500B source limit, allowed under 5KB lockfile limit, redacted & persisted safely
        lock_row = files_by_path["package-lock.json"]
        assert lock_row.retrieval_status == "retrieved"
        assert lock_row.redaction_status == "redacted"
        assert lock_row.redactions_count >= 1
        assert lock_row.sanitized_storage_key is not None and lock_row.sanitized_sha256 is not None
        assert storage.verify_sha256(lock_row.sanitized_storage_key, lock_row.sanitized_sha256)
        persisted_text = storage.read_bytes_bounded(lock_row.sanitized_storage_key, 10_000).decode("utf-8")
        assert secret_token not in persisted_text
        assert "[REDACTED" in persisted_text

        # Oversize poetry.lock skipped explicitly
        big_row = files_by_path["services/poetry.lock"]
        assert big_row.retrieval_status == "skipped"
        assert big_row.skip_reason == "oversize"

        # Fail-closed quarantine check when scanner times out during lockfile retrieval
        q_sync = client.post(
            f"/api/v1/github/repositories/{repo_id}/sync",
            json={"mode": "force_full", "scope": "source_retrieval"},
            headers=headers,
        )
        assert q_sync.status_code == 202

        hanging_executor = IsolatedSecretScannerExecutor(
            timeout_seconds=0.35,
            startup_timeout_seconds=5.0,
            child_target=_hanging_scan_worker,
        )
        q_sync_service = GitHubRepositorySyncService(
            github_service=gh_service,
            storage=storage,
            settings=settings,
        )
        q_sync_service._scanner = hanging_executor
        q_worker = GitHubSyncWorker(
            session_factory=sf,
            sync_service=q_sync_service,
            storage=storage,
            settings=settings,
        )
        try:
            assert q_worker.run_once() is True
            db_session.expire_all()
            repo_row_q = db_session.get(GitHubRepository, repo_id)
            assert repo_row_q is not None
            # Failed quarantined sync MUST preserve prior valid active snapshot and refuse partial activation
            assert repo_row_q.active_sync_id == repo_row.active_sync_id
            assert repo_row_q.sync_status == "failed"
            assert repo_row_q.last_sync_error_code == "SECRET_REDACTION_FAILED"
            failed_sync_id = uuid.UUID(q_sync.json()["id"])
            failed_job = db_session.get(GitHubSyncJob, failed_sync_id)
            assert failed_job is not None
            assert failed_job.status == "failed"
            assert failed_job.error_code == "SECRET_REDACTION_FAILED"
        finally:
            hanging_executor.close()
    finally:
        app.dependency_overrides.pop(get_github_service, None)


def test_stage3a_dependency_models_composite_fk_isolation_and_constraints(db_session: Session):
    alice = _create_user(db_session, "alice-3a@example.com")
    bob = _create_user(db_session, "bob-3a@example.com")

    repo_a, sync_a1, manifest_a1, lock_a1 = _create_repo_snapshot_and_files(
        db_session,
        owner_id=alice.id,
        github_repo_id=8001,
        full_name="alice/app",
        commit_sha="c1",
    )
    sync_a2 = GitHubRepositorySync(
        id=uuid.uuid4(),
        repository_id=repo_a.id,
        owner_id=alice.id,
        branch="main",
        commit_sha="c2",
        tree_sha="tree-c2",
        sync_mode="auto",
        sync_scope="source_retrieval",
        status="completed",
    )
    db_session.add(sync_a2)
    db_session.flush()
    manifest_a2 = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync_a2.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        commit_sha="c2",
        path="package.json",
        git_mode="100644",
        blob_sha="blob-c2",
        size_bytes=100,
        sanitized_size_bytes=100,
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    db_session.add(manifest_a2)
    db_session.flush()

    repo_b, sync_b1, manifest_b1, _ = _create_repo_snapshot_and_files(
        db_session,
        owner_id=bob.id,
        github_repo_id=8002,
        full_name="bob/other",
        commit_sha="b1",
    )

    # 1. Run must match sync's repository and owner
    bad_owner_run = GitHubRepositoryDependencyRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=bob.id,  # wrong owner for sync_a1
        commit_sha="c1",
        analyzer_version="3.1.0",
        status="completed",
        is_active=True,
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(bad_owner_run)
            db_session.flush()

    run_a1 = GitHubRepositoryDependencyRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        commit_sha="c1",
        analyzer_version="3.1.0",
        status="completed",
        is_active=True,
    )
    db_session.add(run_a1)
    db_session.flush()

    # 2. Enforce at most one active and one staging run per sync
    dup_active_run = GitHubRepositoryDependencyRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        commit_sha="c1",
        analyzer_version="3.1.0",
        status="completed",
        is_active=True,
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(dup_active_run)
            db_session.flush()

    staging_1 = GitHubRepositoryDependencyRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        commit_sha="c1",
        analyzer_version="3.1.1",
        status="staging",
        is_active=False,
    )
    db_session.add(staging_1)
    db_session.flush()

    dup_staging = GitHubRepositoryDependencyRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        commit_sha="c1",
        analyzer_version="3.1.2",
        status="staging",
        is_active=False,
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(dup_staging)
            db_session.flush()

    # 3. Cross-snapshot manifest_file_id rejected by composite FK
    cross_snapshot_dep = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=manifest_a2.id,  # belongs to sync_a2, not sync_a1!
        ecosystem="npm",
        package_name="react",
        normalized_name="react",
        version_source="lockfile",
        dependency_key="npm:react:19.0.0:direct",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(cross_snapshot_dep)
            db_session.flush()

    # 4. Cross-owner lockfile_file_id rejected by composite FK
    cross_owner_dep = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=manifest_a1.id,
        lockfile_file_id=manifest_b1.id,  # belongs to bob!
        ecosystem="npm",
        package_name="react",
        normalized_name="react",
        version_source="lockfile",
        dependency_key="npm:react:19.0.0:cross-owner",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(cross_owner_dep)
            db_session.flush()

    # 5. Both manifest_file_id and lockfile_file_id NULL rejected by ck_gh_deps_has_source_file
    sourceless_dep = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=None,
        lockfile_file_id=None,
        ecosystem="npm",
        package_name="react",
        normalized_name="react",
        version_source="lockfile",
        dependency_key="npm:react:sourceless",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(sourceless_dep)
            db_session.flush()

    # 6. Valid parent & transitive dependencies and edge within run_a1
    dep_parent = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=manifest_a1.id,
        lockfile_file_id=lock_a1.id,
        ecosystem="npm",
        package_name="express",
        normalized_name="express",
        declared_requirement="^4.21.0",
        resolved_version="4.21.2",
        version_source="lockfile",
        dependency_depth="direct",
        dependency_scope="runtime",
        relationship_source="lockfile_graph",
        manifest_path="package.json",
        lockfile_path="package-lock.json",
        dependency_key="package.json|npm|express|4.21.2|runtime",
    )
    dep_child = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=None,
        lockfile_file_id=lock_a1.id,
        ecosystem="npm",
        package_name="accepts",
        normalized_name="accepts",
        declared_requirement=None,
        resolved_version="1.3.8",
        version_source="lockfile",
        dependency_depth="transitive",
        dependency_scope="runtime",
        relationship_source="lockfile_graph",
        manifest_path=None,
        lockfile_path="package-lock.json",
        dependency_key="package-lock.json|npm|accepts|1.3.8|runtime",
    )
    dep_other_run = GitHubRepositoryDependency(
        id=uuid.uuid4(),
        dependency_run_id=staging_1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        manifest_file_id=manifest_a1.id,
        ecosystem="npm",
        package_name="express",
        normalized_name="express",
        version_source="manifest_range_only",
        dependency_key="staging|express",
    )
    db_session.add_all([dep_parent, dep_child, dep_other_run])
    db_session.flush()

    valid_edge = GitHubRepositoryDependencyEdge(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        parent_dependency_id=dep_parent.id,
        child_dependency_id=dep_child.id,
        relationship_type="requires",
    )
    db_session.add(valid_edge)
    db_session.flush()

    # 7. Reject self-loop edges and cross-run edges
    self_edge = GitHubRepositoryDependencyEdge(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        parent_dependency_id=dep_parent.id,
        child_dependency_id=dep_parent.id,
        relationship_type="requires",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(self_edge)
            db_session.flush()

    cross_run_edge = GitHubRepositoryDependencyEdge(
        id=uuid.uuid4(),
        dependency_run_id=run_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a.id,
        owner_id=alice.id,
        parent_dependency_id=dep_parent.id,
        child_dependency_id=dep_other_run.id,  # belongs to staging_1!
        relationship_type="requires",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(cross_run_edge)
            db_session.flush()
