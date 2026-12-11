"""Stage 2C-1 verification: PostgreSQL composite constraints and bounded storage reads."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
)
from app.models.user import User
from app.services.storage_service import LocalStorageBackend, StorageError


def _create_user(db: Session, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        full_name="Stage 2C Test User",
        email=email,
        hashed_password=hash_password("RaihaSecure123!"),
        role="member",
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _create_repo_snapshot_and_file(
    db: Session,
    *,
    owner_id: uuid.UUID,
    github_repo_id: int,
    full_name: str,
    commit_sha: str,
    path: str,
) -> tuple[GitHubRepository, GitHubRepositorySync, GitHubRepositoryFile]:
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

    file_row = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path=path,
        git_mode="100644",
        blob_sha=f"blob-{commit_sha}",
        size_bytes=128,
        sanitized_size_bytes=128,
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    db.add(file_row)
    db.flush()
    return repo, sync, file_row


def test_stage2c1_postgres_composite_fk_and_partial_index_enforcement(db_session: Session):
    alice = _create_user(db_session, "alice-2c1@example.com")
    bob = _create_user(db_session, "bob-2c1@example.com")

    repo_a1, sync_a1, file_a1 = _create_repo_snapshot_and_file(
        db_session,
        owner_id=alice.id,
        github_repo_id=5001,
        full_name="acme/repo-one",
        commit_sha="commit-c1",
        path="src/main.py",
    )
    # Second snapshot C2 on same repo_a1
    sync_a2 = GitHubRepositorySync(
        id=uuid.uuid4(),
        repository_id=repo_a1.id,
        owner_id=alice.id,
        branch="main",
        commit_sha="commit-c2",
        tree_sha="tree-c2",
        sync_mode="auto",
        sync_scope="source_retrieval",
        status="completed",
    )
    db_session.add(sync_a2)
    db_session.flush()
    file_a2 = GitHubRepositoryFile(
        id=uuid.uuid4(),
        sync_id=sync_a2.id,
        repository_id=repo_a1.id,
        owner_id=alice.id,
        commit_sha="commit-c2",
        path="assets/logo.png",
        git_mode="100644",
        blob_sha="blob-logo",
        size_bytes=512,
        is_binary=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        skip_reason="binary_file",
    )
    db_session.add(file_a2)
    db_session.flush()

    # Different repo owned by Alice & repo owned by Bob
    repo_a_other, sync_a_other, file_a_other = _create_repo_snapshot_and_file(
        db_session,
        owner_id=alice.id,
        github_repo_id=5002,
        full_name="acme/repo-two",
        commit_sha="commit-other",
        path="app.ts",
    )
    repo_bob, sync_bob, file_bob = _create_repo_snapshot_and_file(
        db_session,
        owner_id=bob.id,
        github_repo_id=5003,
        full_name="bob-org/repo-bob",
        commit_sha="commit-bob",
        path="README.md",
    )

    run_a1 = GitHubRepositoryClassificationRun(
        id=uuid.uuid4(),
        sync_id=sync_a1.id,
        repository_id=repo_a1.id,
        owner_id=alice.id,
        commit_sha="commit-c1",
        classifier_version="2c.1.0",
        status="completed",
        is_active=True,
        primary_language="Python",
        total_files_evaluated=1,
        classified_files_count=1,
    )
    run_a2 = GitHubRepositoryClassificationRun(
        id=uuid.uuid4(),
        sync_id=sync_a2.id,
        repository_id=repo_a1.id,
        owner_id=alice.id,
        commit_sha="commit-c2",
        classifier_version="2c.1.0",
        status="staging",
        is_active=False,
        total_files_evaluated=1,
        metadata_only_files_count=1,
    )
    db_session.add_all([run_a1, run_a2])
    db_session.commit()

    # 1. Valid same-snapshot references accepted (including canonical binary_or_asset / unclassified)
    valid_c1 = GitHubRepositoryFileClassification(
        classification_run_id=run_a1.id,
        file_id=file_a1.id,
        sync_id=sync_a1.id,
        repository_id=repo_a1.id,
        owner_id=alice.id,
        path=file_a1.path,
        classification_status="classified",
        primary_language="Python",
        file_category="source",
        detection_method="extension",
        confidence="high",
        classifier_version="2c.1.0",
    )
    valid_c2 = GitHubRepositoryFileClassification(
        classification_run_id=run_a2.id,
        file_id=file_a2.id,
        sync_id=sync_a2.id,
        repository_id=repo_a1.id,
        owner_id=alice.id,
        path=file_a2.path,
        classification_status="metadata_only",
        primary_language=None,
        file_category="binary_or_asset",
        detection_method="metadata_only",
        confidence="high",
        classifier_version="2c.1.0",
    )
    db_session.add_all([valid_c1, valid_c2])
    db_session.commit()

    # 2. PostgreSQL rejects cross-snapshot file_id (file from sync_a2 linked to run_a1 on sync_a1)
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO github_repository_file_classifications "
                "(id, classification_run_id, file_id, sync_id, repository_id, owner_id, "
                "path, classification_status, file_category, detection_method, confidence, classifier_version) "
                "VALUES (:id, :run_id, :file_id, :sync_id, :repo_id, :owner_id, "
                "'assets/logo.png', 'unclassified', 'unclassified', 'fallback', 'low', '2c.1.0')"
            ),
            {
                "id": uuid.uuid4(),
                "run_id": run_a1.id,
                "file_id": file_a2.id,
                "sync_id": sync_a1.id,
                "repo_id": repo_a1.id,
                "owner_id": alice.id,
            },
        )
    db_session.rollback()

    # 3. PostgreSQL rejects cross-repository file_id (file from repo_a_other linked to run_a1)
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO github_repository_file_classifications "
                "(id, classification_run_id, file_id, sync_id, repository_id, owner_id, "
                "path, classification_status, file_category, detection_method, confidence, classifier_version) "
                "VALUES (:id, :run_id, :file_id, :sync_id, :repo_id, :owner_id, "
                "'app.ts', 'classified', 'source', 'extension', 'high', '2c.1.0')"
            ),
            {
                "id": uuid.uuid4(),
                "run_id": run_a1.id,
                "file_id": file_a_other.id,
                "sync_id": sync_a1.id,
                "repo_id": repo_a1.id,
                "owner_id": alice.id,
            },
        )
    db_session.rollback()

    # 4. PostgreSQL rejects cross-owner run or file classification
    with pytest.raises(IntegrityError):
        db_session.add(
            GitHubRepositoryClassificationRun(
                sync_id=sync_a1.id,
                repository_id=repo_a1.id,
                owner_id=bob.id,
                commit_sha="commit-c1",
                classifier_version="2c.1.0",
                status="completed",
                is_active=False,
            )
        )
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO github_repository_file_classifications "
                "(id, classification_run_id, file_id, sync_id, repository_id, owner_id, "
                "path, classification_status, file_category, detection_method, confidence, classifier_version) "
                "VALUES (:id, :run_id, :file_id, :sync_id, :repo_id, :owner_id, "
                "'README.md', 'classified', 'documentation', 'extension', 'high', '2c.1.0')"
            ),
            {
                "id": uuid.uuid4(),
                "run_id": run_a1.id,
                "file_id": file_bob.id,
                "sync_id": sync_bob.id,
                "repo_id": repo_bob.id,
                "owner_id": bob.id,
            },
        )
    db_session.rollback()

    # 5. At most one active run per sync and one staging run per sync
    with pytest.raises(IntegrityError):
        db_session.add(
            GitHubRepositoryClassificationRun(
                sync_id=sync_a1.id,
                repository_id=repo_a1.id,
                owner_id=alice.id,
                commit_sha="commit-c1",
                classifier_version="2c.2.0",
                status="completed",
                is_active=True,
            )
        )
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        db_session.add(
            GitHubRepositoryClassificationRun(
                sync_id=sync_a2.id,
                repository_id=repo_a1.id,
                owner_id=alice.id,
                commit_sha="commit-c2",
                classifier_version="2c.2.0",
                status="staging",
                is_active=False,
            )
        )
        db_session.commit()
    db_session.rollback()


def test_stage2c1_local_storage_read_bytes_bounded(tmp_path):
    storage = LocalStorageBackend(tmp_path / "storage")
    payload = b"0123456789ABCDEF"  # 16 bytes
    key = storage.save_bytes_atomic("github_repos/u1/r1/sample.txt", payload)

    # Below, exact, and above limit
    assert storage.read_bytes_bounded(key, 6) == b"012345"
    assert storage.read_bytes_bounded(key, 16) == payload
    assert storage.read_bytes_bounded(key, 1024) == payload

    # Binary mode check (non-UTF8 bytes preserved untouched without decoding)
    raw_bin = b"\x89PNG\r\n\x1a\n\x00\xff\xfe"
    bin_key = storage.save_bytes_atomic("github_repos/u1/r1/bin.dat", raw_bin)
    assert storage.read_bytes_bounded(bin_key, 8) == raw_bin[:8]
    assert storage.read_bytes_bounded(bin_key, 64) == raw_bin

    # Invalid limits rejected
    for bad_limit in (0, -1, -100, True, False):
        with pytest.raises(StorageError):
            storage.read_bytes_bounded(key, bad_limit)  # type: ignore[arg-type]

    # Missing object and traversal rejected
    with pytest.raises(StorageError):
        storage.read_bytes_bounded("github_repos/u1/r1/missing.txt", 32)
    with pytest.raises(StorageError):
        storage.read_bytes_bounded("../../etc/passwd", 32)
    with pytest.raises(StorageError):
        storage.read_bytes_bounded("github_repos/u1\x00/bad.txt", 32)
