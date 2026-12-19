"""Durable storage cleanup & orphan reconciliation for sanitized GitHub repository blobs."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.models.github import GitHubBlobCleanupTask, GitHubRepositoryFile, GitHubSyncJob
from app.services.storage_service import LocalStorageBackend, StorageError


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class GitHubBlobCleanupManager:
    """Safely deletes obsolete sanitized blobs only when zero DB snapshots reference them."""

    @staticmethod
    def enqueue_keys(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repository_id: uuid.UUID | None,
        storage_keys: list[str],
        reason: str,
        commit: bool = False,
    ) -> int:
        unique_keys = [k for k in dict.fromkeys(storage_keys) if k]
        if not unique_keys:
            return 0
        for key in unique_keys:
            db.add(
                GitHubBlobCleanupTask(
                    owner_id=owner_id,
                    repository_id=repository_id,
                    storage_key=key[:512],
                    reason=reason[:48],
                    status="pending",
                )
            )
        if commit:
            db.commit()
        else:
            db.flush()
        return len(unique_keys)

    @staticmethod
    def _is_key_referenced(db: Session, storage_key: str) -> bool:
        return bool(
            db.scalar(
                select(
                    exists().where(
                        GitHubRepositoryFile.sanitized_storage_key == storage_key
                    )
                )
            )
        )

    def process_due_tasks(
        self,
        db: Session,
        *,
        storage: LocalStorageBackend,
        batch_limit: int = 100,
    ) -> int:
        now = _utcnow()
        tasks = list(
            db.scalars(
                select(GitHubBlobCleanupTask)
                .where(
                    GitHubBlobCleanupTask.status == "pending",
                    or_(
                        GitHubBlobCleanupTask.next_retry_at.is_(None),
                        GitHubBlobCleanupTask.next_retry_at <= now,
                    ),
                )
                .order_by(GitHubBlobCleanupTask.created_at.asc())
                .limit(batch_limit)
                .with_for_update(skip_locked=True)
            ).all()
        )
        if not tasks:
            return 0

        processed = 0
        for task in tasks:
            task.attempt_count += 1
            try:
                if not self._is_key_referenced(db, task.storage_key):
                    storage.delete(task.storage_key)
                task.status = "completed"
                task.completed_at = now
                task.error_message = None
            except StorageError as exc:
                if task.attempt_count >= 5:
                    task.status = "failed"
                    task.completed_at = now
                    task.error_message = type(exc).__name__
                else:
                    delay = min(300, 2 ** task.attempt_count)
                    task.next_retry_at = now + timedelta(seconds=delay)
                    task.error_message = type(exc).__name__
            processed += 1

        db.commit()
        return processed

    def reconcile_orphaned_blobs(
        self,
        db: Session,
        *,
        storage: LocalStorageBackend,
        grace_seconds: int = 3600,
        now_epoch: float | None = None,
    ) -> int:
        """Remove unreferenced storage artifacts strictly older than grace_seconds."""
        current_epoch = now_epoch if now_epoch is not None else time.time()
        cutoff_epoch = current_epoch - max(1, grace_seconds)
        active_repo_ids = set(
            db.scalars(
                select(GitHubSyncJob.repository_id).where(
                    GitHubSyncJob.status.in_(("queued", "processing"))
                )
            ).all()
        )

        removed = 0
        for prefix_name in ("github_repos", "github_binary_assets"):
            repos_root = storage.root_dir / prefix_name
            if not repos_root.is_dir():
                continue
            for owner_dir in repos_root.iterdir():
                if not owner_dir.is_dir():
                    continue
                for repo_dir in owner_dir.iterdir():
                    if not repo_dir.is_dir():
                        continue
                    try:
                        repo_uuid = uuid.UUID(repo_dir.name)
                    except ValueError:
                        repo_uuid = None
                    if repo_uuid is not None and repo_uuid in active_repo_ids:
                        continue

                    for artifact in list(repo_dir.iterdir()):
                        if not artifact.is_file():
                            continue
                        try:
                            mtime = artifact.stat().st_mtime
                        except OSError:
                            continue
                        if mtime >= cutoff_epoch:
                            continue

                        if artifact.name.startswith(".tmp_"):
                            try:
                                artifact.unlink(missing_ok=True)
                                removed += 1
                            except OSError:
                                pass
                            continue

                        rel_key = artifact.relative_to(storage.root_dir).as_posix()
                        if self._is_key_referenced(db, rel_key):
                            continue
                        has_pending_cleanup = bool(
                            db.scalar(
                                select(
                                    exists().where(
                                        GitHubBlobCleanupTask.storage_key == rel_key,
                                        GitHubBlobCleanupTask.status == "pending",
                                    )
                                )
                            )
                        )
                        if has_pending_cleanup:
                            continue
                        try:
                            storage.delete(rel_key)
                            removed += 1
                        except StorageError:
                            pass

        return removed
