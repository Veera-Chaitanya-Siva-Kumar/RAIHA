"""Durable PostgreSQL job queue manager for GitHub repository synchronization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.github.client import GitHubRemoteRepoRecord, redact_github_secrets
from app.github.exceptions import (
    GitHubDuplicateSyncJobError,
    GitHubNotConnectedError,
    GitHubReconnectRequiredError,
    GitHubRepositoryNotAccessibleError,
    GitHubSyncNotCancellableError,
)
from app.models.github import (
    GitHubConnection,
    GitHubRepository,
    GitHubRepositorySync,
    GitHubSyncJob,
)

ACTIVE_SYNC_JOB_STATUSES = ("queued", "processing")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TreeDiscoveryResult:
    """In-memory Stage 2A tree-discovery result committed atomically in Tx 4."""

    branch: str
    commit_sha: str | None
    tree_sha: str | None
    sync_mode: str
    is_partial: bool
    tree_truncated: bool
    truncation_strategy: str
    files_discovered: int
    directories_discovered: int
    symlinks_detected: int
    submodules_detected: int
    excluded_entries_count: int
    partial_reasons: list[str]
    sync_summary: dict[str, Any]


class _CancelledSyncError(Exception):
    """Internal control-flow signal when a user cancels an active sync job."""


class GitHubSyncJobManager:
    """Manages short-transaction claiming, heartbeats, recovery, cancellation, and finalization."""

    @staticmethod
    def get_active_job_for_repository(
        db: Session, repository_id: uuid.UUID
    ) -> GitHubSyncJob | None:
        return db.scalar(
            select(GitHubSyncJob).where(
                GitHubSyncJob.repository_id == repository_id,
                GitHubSyncJob.status.in_(ACTIVE_SYNC_JOB_STATUSES),
            )
        )

    @staticmethod
    def get_latest_job_for_repository(
        db: Session, repository_id: uuid.UUID
    ) -> GitHubSyncJob | None:
        return db.scalar(
            select(GitHubSyncJob)
            .where(GitHubSyncJob.repository_id == repository_id)
            .order_by(GitHubSyncJob.created_at.desc())
            .limit(1)
        )

    @staticmethod
    def _restored_idle_repo_status(repo: GitHubRepository) -> str:
        if repo.last_synced_commit_sha or repo.sync_summary:
            if repo.sync_summary.get("is_partial"):
                return "partially_completed"
            return "tree_discovered"
        return "not_synced"

    def enqueue_sync_job(
        self,
        db: Session,
        *,
        repository: GitHubRepository,
        owner_id: uuid.UUID,
        sync_mode: str = "auto",
        max_attempts: int | None = None,
    ) -> GitHubSyncJob:
        if not repository.is_accessible:
            raise GitHubRepositoryNotAccessibleError()

        connection = db.scalar(
            select(GitHubConnection).where(GitHubConnection.user_id == owner_id)
        )
        if connection is None:
            raise GitHubNotConnectedError()
        if connection.reconnect_required:
            raise GitHubReconnectRequiredError()
        if not connection.is_active or not connection.encrypted_access_token:
            raise GitHubNotConnectedError()

        existing = self.get_active_job_for_repository(db, repository.id)
        if existing is not None:
            raise GitHubDuplicateSyncJobError()

        settings = get_settings()
        job = GitHubSyncJob(
            repository_id=repository.id,
            owner_id=owner_id,
            job_scope="tree_discovery",
            sync_mode=sync_mode,
            status="queued",
            progress_phase="queued",
            attempt_count=0,
            max_attempts=max_attempts or settings.github_sync_job_max_attempts,
        )
        repository.sync_status = "queued"
        repository.last_sync_error_code = None
        db.add(job)

        try:
            db.commit()
            db.refresh(job)
        except IntegrityError as exc:
            db.rollback()
            if self.get_active_job_for_repository(db, repository.id) is not None:
                raise GitHubDuplicateSyncJobError() from exc
            raise
        return job

    def request_cancel_job(
        self,
        db: Session,
        *,
        repository: GitHubRepository,
        owner_id: uuid.UUID,
    ) -> GitHubSyncJob:
        job = db.scalar(
            select(GitHubSyncJob)
            .where(
                GitHubSyncJob.repository_id == repository.id,
                GitHubSyncJob.owner_id == owner_id,
                GitHubSyncJob.status.in_(ACTIVE_SYNC_JOB_STATUSES),
            )
            .with_for_update()
        )
        if job is None:
            raise GitHubSyncNotCancellableError()

        now = _utcnow()
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Synchronization was cancelled before worker execution."
            repository.sync_status = self._restored_idle_repo_status(repository)
        db.commit()
        db.refresh(job)
        return job

    def recover_expired_jobs(
        self, db: Session, *, now: datetime | None = None
    ) -> int:
        current = now or _utcnow()
        expired = list(
            db.scalars(
                select(GitHubSyncJob)
                .where(
                    GitHubSyncJob.status == "processing",
                    GitHubSyncJob.locked_until.is_not(None),
                    GitHubSyncJob.locked_until < current,
                )
                .with_for_update(skip_locked=True)
            ).all()
        )
        if not expired:
            return 0

        recovered = 0
        for job in expired:
            repo = db.get(GitHubRepository, job.repository_id)
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None

            if job.cancel_requested:
                job.status = "cancelled"
                job.completed_at = current
                job.error_code = "CANCELLED_BY_USER"
                job.error_message = "Synchronization was cancelled."
                if repo is not None:
                    repo.sync_status = self._restored_idle_repo_status(repo)
            elif job.attempt_count < job.max_attempts:
                job.status = "queued"
                job.next_retry_at = current
                job.progress_phase = "queued"
                job.error_code = "WORKER_LEASE_EXPIRED"
                job.error_message = (
                    "Previous worker lease expired before completion; job re-queued."
                )
                if repo is not None:
                    repo.sync_status = "queued"
                    repo.last_sync_error_code = job.error_code
            else:
                job.status = "failed"
                job.completed_at = current
                job.error_code = "MAX_RETRIES_EXCEEDED"
                job.error_message = (
                    "Worker lease expired and maximum retry attempts were exhausted."
                )
                if repo is not None:
                    repo.sync_status = "failed"
                    repo.last_sync_error_code = job.error_code
            recovered += 1

        db.commit()
        return recovered

    def claim_next_job(
        self,
        db: Session,
        *,
        worker_id: str,
        lease_seconds: int = 120,
        now: datetime | None = None,
    ) -> GitHubSyncJob | None:
        current = now or _utcnow()
        job = db.scalar(
            select(GitHubSyncJob)
            .where(
                GitHubSyncJob.status == "queued",
                or_(
                    GitHubSyncJob.next_retry_at.is_(None),
                    GitHubSyncJob.next_retry_at <= current,
                ),
            )
            .order_by(GitHubSyncJob.created_at.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None

        job.status = "processing"
        job.attempt_count += 1
        job.worker_id = worker_id
        job.started_at = job.started_at or current
        job.heartbeat_at = current
        job.locked_until = current + timedelta(seconds=lease_seconds)
        job.progress_phase = "claiming"

        repo = db.get(GitHubRepository, job.repository_id)
        if repo is not None:
            repo.sync_status = "synchronizing"
            repo.last_sync_error_code = None

        db.commit()
        db.refresh(job)
        return job

    def renew_lease(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        lease_seconds: int = 120,
    ) -> tuple[bool, bool]:
        current = _utcnow()
        row = db.execute(
            update(GitHubSyncJob)
            .where(
                GitHubSyncJob.id == job_id,
                GitHubSyncJob.status == "processing",
                GitHubSyncJob.worker_id == worker_id,
            )
            .values(
                heartbeat_at=current,
                locked_until=current + timedelta(seconds=lease_seconds),
            )
            .returning(GitHubSyncJob.cancel_requested)
        ).first()
        db.commit()
        if row is None:
            return False, False
        return True, bool(row[0])

    def update_progress(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        phase: str,
        completed: int | None = None,
        total: int | None = None,
    ) -> bool:
        """Update job progress in a short tx and return whether cancellation was requested."""
        values: dict[str, Any] = {"progress_phase": phase[:48]}
        if completed is not None:
            values["progress_completed"] = completed
        if total is not None:
            values["progress_total"] = total

        row = db.execute(
            update(GitHubSyncJob)
            .where(
                GitHubSyncJob.id == job_id,
                GitHubSyncJob.status == "processing",
                GitHubSyncJob.worker_id == worker_id,
            )
            .values(**values)
            .returning(GitHubSyncJob.cancel_requested)
        ).first()
        db.commit()
        if row is None:
            return True
        return bool(row[0])

    def finalize_sync_success(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        remote_repo: GitHubRemoteRepoRecord,
        discovery: TreeDiscoveryResult,
    ) -> GitHubSyncJob | None:
        job = db.scalar(
            select(GitHubSyncJob)
            .where(GitHubSyncJob.id == job_id)
            .with_for_update()
        )
        if job is None:
            return None
        if job.status != "processing" or job.worker_id != worker_id:
            db.commit()
            return job

        repo = db.scalar(
            select(GitHubRepository)
            .where(GitHubRepository.id == job.repository_id)
            .with_for_update()
        )
        now = _utcnow()
        if repo is None:
            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.error_code = "REPOSITORY_DELETED"
            job.error_message = "Registered repository no longer exists."
            db.commit()
            return job

        if job.cancel_requested:
            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Synchronization was cancelled by user."
            repo.sync_status = self._restored_idle_repo_status(repo)
            db.commit()
            db.refresh(job)
            return job

        previous_commit = repo.last_synced_commit_sha

        # Refresh repository metadata and Stage 2A tree-only checkpoint
        repo.full_name = remote_repo.full_name
        repo.owner_login = remote_repo.owner_login
        repo.name = remote_repo.name
        repo.description = remote_repo.description
        repo.html_url = remote_repo.html_url
        repo.default_branch = remote_repo.default_branch
        repo.is_private = remote_repo.is_private
        repo.primary_language = remote_repo.primary_language
        repo.visibility = remote_repo.visibility
        repo.is_accessible = True

        repo.last_synced_at = now
        if discovery.commit_sha is not None:
            repo.last_synced_commit_sha = discovery.commit_sha
        if discovery.tree_sha is not None:
            repo.last_synced_tree_sha = discovery.tree_sha
        repo.last_sync_error_code = None
        repo.intelligence_level = "tree_only"
        repo.sync_status = (
            "partially_completed" if discovery.is_partial else "tree_discovered"
        )
        repo.sync_summary = dict(discovery.sync_summary)

        existing_sync = db.scalar(
            select(GitHubRepositorySync).where(GitHubRepositorySync.job_id == job.id)
        )
        sync_status_val = "partially_completed" if discovery.is_partial else "completed"
        if existing_sync is None:
            db.add(
                GitHubRepositorySync(
                    repository_id=repo.id,
                    owner_id=repo.owner_id,
                    job_id=job.id,
                    branch=discovery.branch,
                    commit_sha=discovery.commit_sha,
                    previous_commit_sha=previous_commit,
                    tree_sha=discovery.tree_sha,
                    sync_mode=discovery.sync_mode,
                    sync_scope="tree_discovery",
                    files_indexed=False,
                    status=sync_status_val,
                    tree_truncated=discovery.tree_truncated,
                    truncation_strategy=discovery.truncation_strategy,
                    files_discovered=discovery.files_discovered,
                    directories_discovered=discovery.directories_discovered,
                    symlinks_detected=discovery.symlinks_detected,
                    submodules_detected=discovery.submodules_detected,
                    excluded_entries_count=discovery.excluded_entries_count,
                    partial_reasons=list(discovery.partial_reasons),
                    sync_summary=dict(discovery.sync_summary),
                    started_at=job.started_at,
                    completed_at=now,
                )
            )

        job.status = sync_status_val
        job.progress_phase = "completed"
        job.completed_at = now
        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = None
        job.error_message = None

        db.commit()
        db.refresh(job)
        return job

    def record_cancelled(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
    ) -> GitHubSyncJob | None:
        job = db.scalar(
            select(GitHubSyncJob)
            .where(GitHubSyncJob.id == job_id)
            .with_for_update()
        )
        if job is None:
            return None
        if job.status != "processing" or job.worker_id != worker_id:
            db.commit()
            return job

        now = _utcnow()
        job.status = "cancelled"
        job.completed_at = now
        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = "CANCELLED_BY_USER"
        job.error_message = "Synchronization was cancelled."

        repo = db.get(GitHubRepository, job.repository_id)
        if repo is not None:
            repo.sync_status = self._restored_idle_repo_status(repo)
        db.commit()
        db.refresh(job)
        return job

    def record_transient_failure(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        error_code: str,
        error_message: str,
        retry_after_seconds: int | None = None,
    ) -> GitHubSyncJob | None:
        job = db.scalar(
            select(GitHubSyncJob)
            .where(GitHubSyncJob.id == job_id)
            .with_for_update()
        )
        if job is None:
            return None
        if job.status != "processing" or job.worker_id != worker_id:
            db.commit()
            return job

        now = _utcnow()
        safe_code = redact_github_secrets(error_code)[:64]
        safe_msg = redact_github_secrets(error_message)[:500]
        repo = db.get(GitHubRepository, job.repository_id)

        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = safe_code
        job.error_message = safe_msg

        if job.cancel_requested:
            job.status = "cancelled"
            job.completed_at = now
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Synchronization was cancelled."
            if repo is not None:
                repo.sync_status = self._restored_idle_repo_status(repo)
        elif job.attempt_count < job.max_attempts:
            exp_backoff = min(300, 2 ** max(1, job.attempt_count))
            delay = max(retry_after_seconds or 0, exp_backoff)
            job.status = "queued"
            job.progress_phase = "queued"
            job.next_retry_at = now + timedelta(seconds=delay)
            if repo is not None:
                repo.sync_status = "queued"
                repo.last_sync_error_code = safe_code
        else:
            job.status = "failed"
            job.completed_at = now
            if repo is not None:
                repo.sync_status = "failed"
                repo.last_sync_error_code = safe_code

        db.commit()
        db.refresh(job)
        return job

    def record_terminal_failure(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        error_code: str,
        error_message: str,
        target_repo_status: str = "failed",
        mark_inaccessible: bool = False,
    ) -> GitHubSyncJob | None:
        job = db.scalar(
            select(GitHubSyncJob)
            .where(GitHubSyncJob.id == job_id)
            .with_for_update()
        )
        if job is None:
            return None
        if job.status != "processing" or job.worker_id != worker_id:
            db.commit()
            return job

        now = _utcnow()
        safe_code = redact_github_secrets(error_code)[:64]
        safe_msg = redact_github_secrets(error_message)[:500]

        job.status = "failed"
        job.completed_at = now
        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = safe_code
        job.error_message = safe_msg

        repo = db.get(GitHubRepository, job.repository_id)
        if repo is not None:
            repo.sync_status = target_repo_status
            repo.last_sync_error_code = safe_code
            if mark_inaccessible:
                repo.is_accessible = False

        db.commit()
        db.refresh(job)
        return job
