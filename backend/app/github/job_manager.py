"""Durable PostgreSQL job queue & commit-scoped snapshot manager for GitHub synchronization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.github.cleanup import GitHubBlobCleanupManager
from app.github.client import GitHubRemoteRepoRecord, redact_github_secrets
from app.github.exceptions import (
    GitHubAlreadyClassifiedError,
    GitHubClassificationRequiresSourcesError,
    GitHubDuplicateSyncJobError,
    GitHubNotConnectedError,
    GitHubReconnectRequiredError,
    GitHubRepositoryNotAccessibleError,
    GitHubSyncNotCancellableError,
)
from app.models.github import (
    GitHubConnection,
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)

ACTIVE_SYNC_JOB_STATUSES = ("queued", "processing")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TreeDiscoveryResult:
    """In-memory Stage 2A/2B sync summary committed atomically in Tx 4."""

    branch: str
    commit_sha: str | None
    tree_sha: str | None
    sync_mode: str
    sync_scope: str
    is_partial: bool
    tree_truncated: bool
    truncation_strategy: str
    files_discovered: int
    directories_discovered: int
    symlinks_detected: int
    submodules_detected: int
    excluded_entries_count: int
    files_retrieved: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    files_quarantined: int = 0
    secrets_redacted_total: int = 0
    sanitized_bytes_persisted: int = 0
    partial_reasons: list[str] = ()  # type: ignore[assignment]
    sync_summary: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.partial_reasons == ():
            object.__setattr__(self, "partial_reasons", [])
        if self.sync_summary is None:
            object.__setattr__(self, "sync_summary", {})


@dataclass(frozen=True)
class StagedFileRecord:
    """Validated file metadata + optional sanitized storage reference staged into DB."""

    path: str
    git_mode: str
    blob_sha: str | None
    size_bytes: int
    sanitized_size_bytes: int | None
    is_binary: bool
    is_symlink: bool
    is_submodule: bool
    encoding: str | None
    retrieval_status: str
    redaction_status: str
    skip_reason: str | None
    sanitized_storage_key: str | None
    sanitized_sha256: str | None
    redactions_count: int
    redaction_findings: list[dict[str, Any]]
    error_code: str | None = None
    error_message: str | None = None
    processed_at: datetime | None = None


class _CancelledSyncError(Exception):
    """Internal control-flow signal when a user cancels an active sync job."""


class GitHubSyncJobManager:
    """Manages short-transaction claiming, heartbeats, staging, activation, and recovery."""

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
        if repo.active_sync_id is not None or repo.last_synced_commit_sha or repo.sync_summary:
            if repo.sync_summary.get("is_partial"):
                return "partially_completed"
            if repo.intelligence_level in ("sources_redacted", "classified"):
                return "sources_retrieved"
            if repo.intelligence_level == "tree_only" or repo.last_synced_commit_sha:
                return "tree_discovered"
        return "not_synced"

    def _cleanup_abandoned_staging_for_job(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        terminal_status: str,
        reason: str,
    ) -> None:
        staging = db.scalar(
            select(GitHubRepositorySync)
            .where(
                GitHubRepositorySync.job_id == job_id,
                GitHubRepositorySync.status == "staging",
            )
            .with_for_update()
        )
        if staging is None:
            return

        keys = [
            k
            for k in db.scalars(
                select(GitHubRepositoryFile.sanitized_storage_key).where(
                    GitHubRepositoryFile.sync_id == staging.id,
                    GitHubRepositoryFile.sanitized_storage_key.is_not(None),
                )
            ).all()
            if k
        ]
        db.execute(
            delete(GitHubRepositoryFile).where(
                GitHubRepositoryFile.sync_id == staging.id
            )
        )
        staging.status = terminal_status
        staging.completed_at = _utcnow()
        if keys:
            GitHubBlobCleanupManager.enqueue_keys(
                db,
                owner_id=staging.owner_id,
                repository_id=staging.repository_id,
                storage_keys=keys,
                reason=reason,
                commit=False,
            )

    def _cleanup_stale_staging_for_repository(
        self,
        db: Session,
        *,
        repository_id: uuid.UUID,
        exclude_job_id: uuid.UUID,
    ) -> None:
        stale_list = list(
            db.scalars(
                select(GitHubRepositorySync)
                .where(
                    GitHubRepositorySync.repository_id == repository_id,
                    GitHubRepositorySync.status == "staging",
                    or_(
                        GitHubRepositorySync.job_id.is_(None),
                        GitHubRepositorySync.job_id != exclude_job_id,
                    ),
                )
                .with_for_update()
            ).all()
        )
        now = _utcnow()
        for stale in stale_list:
            keys = [
                k
                for k in db.scalars(
                    select(GitHubRepositoryFile.sanitized_storage_key).where(
                        GitHubRepositoryFile.sync_id == stale.id,
                        GitHubRepositoryFile.sanitized_storage_key.is_not(None),
                    )
                ).all()
                if k
            ]
            db.execute(
                delete(GitHubRepositoryFile).where(
                    GitHubRepositoryFile.sync_id == stale.id
                )
            )
            stale.status = "failed"
            stale.completed_at = now
            if keys:
                GitHubBlobCleanupManager.enqueue_keys(
                    db,
                    owner_id=stale.owner_id,
                    repository_id=stale.repository_id,
                    storage_keys=keys,
                    reason="stale_staging_reclaimed",
                    commit=False,
                )

    def enqueue_sync_job(
        self,
        db: Session,
        *,
        repository: GitHubRepository,
        owner_id: uuid.UUID,
        sync_mode: str = "auto",
        job_scope: str = "source_retrieval",
        max_attempts: int | None = None,
    ) -> GitHubSyncJob:
        if job_scope == "source_classification":
            return self.enqueue_classification_job(
                db,
                repository=repository,
                owner_id=owner_id,
                force=(sync_mode == "force_full"),
                max_attempts=max_attempts,
            )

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
            job_scope=job_scope,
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

    def enqueue_classification_job(
        self,
        db: Session,
        *,
        repository: GitHubRepository,
        owner_id: uuid.UUID,
        force: bool = False,
        max_attempts: int | None = None,
    ) -> GitHubSyncJob:
        existing = self.get_active_job_for_repository(db, repository.id)
        if existing is not None:
            raise GitHubDuplicateSyncJobError()

        if repository.active_sync_id is None:
            raise GitHubClassificationRequiresSourcesError()
        active_sync = db.get(GitHubRepositorySync, repository.active_sync_id)
        if (
            active_sync is None
            or active_sync.repository_id != repository.id
            or active_sync.owner_id != owner_id
            or active_sync.sync_scope == "tree_discovery"
        ):
            raise GitHubClassificationRequiresSourcesError()

        settings = get_settings()
        if not force:
            completed_active = db.scalar(
                select(GitHubRepositoryClassificationRun).where(
                    GitHubRepositoryClassificationRun.sync_id == active_sync.id,
                    GitHubRepositoryClassificationRun.repository_id == repository.id,
                    GitHubRepositoryClassificationRun.owner_id == owner_id,
                    GitHubRepositoryClassificationRun.is_active.is_(True),
                    GitHubRepositoryClassificationRun.status == "completed",
                    GitHubRepositoryClassificationRun.classifier_version
                    == settings.github_sync_classifier_version,
                )
            )
            if completed_active is not None:
                raise GitHubAlreadyClassifiedError()

        job = GitHubSyncJob(
            repository_id=repository.id,
            owner_id=owner_id,
            job_scope="source_classification",
            sync_mode="force_full" if force else "auto",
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
            self._cleanup_abandoned_staging_for_job(
                db,
                job_id=job.id,
                terminal_status="cancelled",
                reason="abandoned_staging_cancel",
            )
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
                self._cleanup_abandoned_staging_for_job(
                    db,
                    job_id=job.id,
                    terminal_status="cancelled",
                    reason="abandoned_staging_cancel",
                )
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
                self._cleanup_abandoned_staging_for_job(
                    db,
                    job_id=job.id,
                    terminal_status="failed",
                    reason="abandoned_staging_retries_exhausted",
                )
                job.status = "failed"
                job.completed_at = current
                job.error_code = "MAX_RETRIES_EXCEEDED"
                job.error_message = (
                    "Worker lease expired and maximum retry attempts were exhausted."
                )
                if repo is not None:
                    if job.job_scope == "source_classification" and repo.active_sync_id is not None:
                        stale_cls = db.scalar(
                            select(GitHubRepositoryClassificationRun).where(
                                GitHubRepositoryClassificationRun.sync_id == repo.active_sync_id,
                                GitHubRepositoryClassificationRun.status == "staging",
                            )
                        )
                        if stale_cls is not None:
                            stale_cls.status = "failed"
                            stale_cls.is_active = False
                            stale_cls.error_code = "MAX_RETRIES_EXCEEDED"
                            stale_cls.completed_at = current
                        repo.sync_status = self._restored_idle_repo_status(repo)
                    else:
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

    @staticmethod
    def get_existing_staging_sync_for_job(
        db: Session, job_id: uuid.UUID
    ) -> GitHubRepositorySync | None:
        return db.scalar(
            select(GitHubRepositorySync).where(
                GitHubRepositorySync.job_id == job_id,
                GitHubRepositorySync.status == "staging",
            )
        )

    def get_or_create_staging_sync(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        repository_id: uuid.UUID,
        owner_id: uuid.UUID,
        branch: str,
        commit_sha: str | None,
        previous_commit_sha: str | None,
        tree_sha: str | None,
        sync_mode: str,
        sync_scope: str,
        started_at: datetime | None,
    ) -> GitHubRepositorySync:
        existing = self.get_existing_staging_sync_for_job(db, job_id)
        if existing is not None:
            return existing

        self._cleanup_stale_staging_for_repository(
            db, repository_id=repository_id, exclude_job_id=job_id
        )
        staging = GitHubRepositorySync(
            repository_id=repository_id,
            owner_id=owner_id,
            job_id=job_id,
            branch=branch,
            commit_sha=commit_sha,
            previous_commit_sha=previous_commit_sha,
            tree_sha=tree_sha,
            sync_mode=sync_mode,
            sync_scope=sync_scope,
            files_indexed=False,
            status="staging",
            started_at=started_at,
        )
        db.add(staging)
        db.commit()
        db.refresh(staging)
        return staging

    @staticmethod
    def upsert_staged_files_batch(
        db: Session,
        *,
        sync_id: uuid.UUID,
        repository_id: uuid.UUID,
        owner_id: uuid.UUID,
        commit_sha: str,
        records: list[StagedFileRecord],
    ) -> None:
        if not records:
            return
        sync_row = db.get(GitHubRepositorySync, sync_id)
        if (
            sync_row is None
            or sync_row.status != "staging"
            or sync_row.repository_id != repository_id
            or sync_row.owner_id != owner_id
        ):
            raise ValueError("Target staging snapshot is no longer active.")

        now = _utcnow()
        values_list = [
            {
                "id": uuid.uuid4(),
                "sync_id": sync_id,
                "repository_id": repository_id,
                "owner_id": owner_id,
                "commit_sha": commit_sha,
                "path": item.path[:1024],
                "git_mode": item.git_mode[:16],
                "blob_sha": item.blob_sha,
                "size_bytes": item.size_bytes,
                "sanitized_size_bytes": item.sanitized_size_bytes,
                "is_binary": item.is_binary,
                "is_symlink": item.is_symlink,
                "is_submodule": item.is_submodule,
                "encoding": item.encoding,
                "retrieval_status": item.retrieval_status,
                "redaction_status": item.redaction_status,
                "skip_reason": item.skip_reason,
                "sanitized_storage_key": item.sanitized_storage_key,
                "sanitized_sha256": item.sanitized_sha256,
                "redactions_count": item.redactions_count,
                "redaction_findings": list(item.redaction_findings),
                "error_code": item.error_code,
                "error_message": item.error_message,
                "processed_at": item.processed_at or now,
                "updated_at": now,
            }
            for item in records
        ]

        stmt = pg_insert(GitHubRepositoryFile).values(values_list)
        excluded = stmt.excluded
        upsert_stmt = stmt.on_conflict_do_update(
            constraint="uq_github_repo_files_sync_path",
            set_={
                "commit_sha": excluded.commit_sha,
                "git_mode": excluded.git_mode,
                "blob_sha": excluded.blob_sha,
                "size_bytes": excluded.size_bytes,
                "sanitized_size_bytes": excluded.sanitized_size_bytes,
                "is_binary": excluded.is_binary,
                "is_symlink": excluded.is_symlink,
                "is_submodule": excluded.is_submodule,
                "encoding": excluded.encoding,
                "retrieval_status": excluded.retrieval_status,
                "redaction_status": excluded.redaction_status,
                "skip_reason": excluded.skip_reason,
                "sanitized_storage_key": excluded.sanitized_storage_key,
                "sanitized_sha256": excluded.sanitized_sha256,
                "redactions_count": excluded.redactions_count,
                "redaction_findings": excluded.redaction_findings,
                "error_code": excluded.error_code,
                "error_message": excluded.error_message,
                "processed_at": excluded.processed_at,
                "updated_at": now,
            },
        )
        db.execute(upsert_stmt)
        db.commit()

    def finalize_sync_success(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        remote_repo: GitHubRemoteRepoRecord,
        discovery: TreeDiscoveryResult,
        staging_sync_id: uuid.UUID | None = None,
        keep_job_active: bool = False,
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
            self._cleanup_abandoned_staging_for_job(
                db,
                job_id=job.id,
                terminal_status="cancelled",
                reason="abandoned_staging_cancel",
            )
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
        previous_active_sync_id = repo.active_sync_id

        # Refresh repository metadata cleanly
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

        sync_status_val = "partially_completed" if discovery.is_partial else "completed"

        if staging_sync_id is not None:
            staging = db.scalar(
                select(GitHubRepositorySync)
                .where(
                    GitHubRepositorySync.id == staging_sync_id,
                    GitHubRepositorySync.repository_id == repo.id,
                    GitHubRepositorySync.owner_id == repo.owner_id,
                )
                .with_for_update()
            )
            if staging is None:
                raise ValueError("Staging sync record disappeared prior to activation.")
            staging.status = sync_status_val
            staging.tree_truncated = discovery.tree_truncated
            staging.truncation_strategy = discovery.truncation_strategy
            staging.files_discovered = discovery.files_discovered
            staging.directories_discovered = discovery.directories_discovered
            staging.symlinks_detected = discovery.symlinks_detected
            staging.submodules_detected = discovery.submodules_detected
            staging.excluded_entries_count = discovery.excluded_entries_count
            staging.files_retrieved = discovery.files_retrieved
            staging.files_skipped = discovery.files_skipped
            staging.files_failed = discovery.files_failed
            staging.files_quarantined = discovery.files_quarantined
            staging.secrets_redacted_total = discovery.secrets_redacted_total
            staging.sanitized_bytes_persisted = discovery.sanitized_bytes_persisted
            staging.partial_reasons = list(discovery.partial_reasons)
            staging.sync_summary = dict(discovery.sync_summary)
            staging.completed_at = now
            db.flush()

            # Atomic snapshot activation via composite FK (active_sync_id, id)
            repo.active_sync_id = staging.id
            repo.intelligence_level = "sources_redacted"
            repo.sync_status = (
                "partially_completed" if discovery.is_partial else "sources_retrieved"
            )

            # Supersede previous snapshot & enqueue unreferenced keys for safe deferred delete
            if previous_active_sync_id is not None and previous_active_sync_id != staging.id:
                prev_sync = db.scalar(
                    select(GitHubRepositorySync)
                    .where(GitHubRepositorySync.id == previous_active_sync_id)
                    .with_for_update()
                )
                if prev_sync is not None:
                    prev_sync.status = "superseded"
                old_keys = [
                    k
                    for k in db.scalars(
                        select(GitHubRepositoryFile.sanitized_storage_key).where(
                            GitHubRepositoryFile.sync_id == previous_active_sync_id,
                            GitHubRepositoryFile.sanitized_storage_key.is_not(None),
                        )
                    ).all()
                    if k
                ]
                db.execute(
                    delete(GitHubRepositoryFile).where(
                        GitHubRepositoryFile.sync_id == previous_active_sync_id
                    )
                )
                if old_keys:
                    GitHubBlobCleanupManager.enqueue_keys(
                        db,
                        owner_id=repo.owner_id,
                        repository_id=repo.id,
                        storage_keys=old_keys,
                        reason="superseded_snapshot",
                        commit=False,
                    )
        else:
            # Stage 2A tree-only discovery path preserved intact
            existing_sync = db.scalar(
                select(GitHubRepositorySync).where(GitHubRepositorySync.job_id == job.id)
            )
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
            repo.intelligence_level = "tree_only"
            repo.sync_status = (
                "partially_completed" if discovery.is_partial else "tree_discovered"
            )

        repo.last_synced_at = now
        if discovery.commit_sha is not None:
            repo.last_synced_commit_sha = discovery.commit_sha
        if discovery.tree_sha is not None:
            repo.last_synced_tree_sha = discovery.tree_sha
        repo.last_sync_error_code = None
        repo.sync_summary = dict(discovery.sync_summary)

        if keep_job_active:
            job.progress_phase = "sources_retrieved"
        else:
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

        self._cleanup_abandoned_staging_for_job(
            db,
            job_id=job.id,
            terminal_status="cancelled",
            reason="abandoned_staging_cancel",
        )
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
            self._cleanup_abandoned_staging_for_job(
                db,
                job_id=job.id,
                terminal_status="cancelled",
                reason="abandoned_staging_cancel",
            )
            job.status = "cancelled"
            job.completed_at = now
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Synchronization was cancelled."
            if repo is not None:
                repo.sync_status = self._restored_idle_repo_status(repo)
        elif job.attempt_count < job.max_attempts:
            # Keep staging_sync intact for pinned commit retry resumption
            exp_backoff = min(300, 2 ** max(1, job.attempt_count))
            delay = max(retry_after_seconds or 0, exp_backoff)
            job.status = "queued"
            job.progress_phase = "queued"
            job.next_retry_at = now + timedelta(seconds=delay)
            if repo is not None:
                repo.sync_status = "queued"
                repo.last_sync_error_code = safe_code
        else:
            self._cleanup_abandoned_staging_for_job(
                db,
                job_id=job.id,
                terminal_status="failed",
                reason="abandoned_staging_retries_exhausted",
            )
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

        self._cleanup_abandoned_staging_for_job(
            db,
            job_id=job.id,
            terminal_status="failed",
            reason="abandoned_staging_terminal_failure",
        )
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
