"""Stage 2A tree discovery + Stage 2B secure source retrieval & secret redaction pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import posixpath
import random
import re
import time
import uuid
from collections import Counter, deque
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.github.client import GitHubRemoteRepoRecord, GitHubTreeEntry, redact_github_secrets
from app.github.eligibility import (
    DEFAULT_EXCLUDED_DIR_NAMES,
    EligibilityDecision,
    evaluate_pre_fetch_eligibility,
    strict_decode_text_bytes,
)
from app.github.exceptions import (
    GitHubBlobTooLargeError,
    GitHubEmptyRepositoryError,
    GitHubNotConnectedError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubReconnectRequiredError,
    GitHubResourceNotFoundError,
    GitHubSecretRedactionError,
    GitHubUpstreamError,
)
from app.github.job_manager import (
    GitHubSyncJobManager,
    StagedFileRecord,
    TreeDiscoveryResult,
    _CancelledSyncError,
)
from app.github.secret_scanner import IsolatedSecretScannerExecutor
from app.github.service import GitHubIntegrationService
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.services.storage_service import LocalStorageBackend, StorageError

logger = logging.getLogger("raiha.github.sync")

_BATCH_COMMIT_SIZE = 20
_BINARY_PLAINTEXT_KEY_RE = re.compile(
    rb"-----BEGIN (?:RSA |DSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"
)


def _is_non_retryable_scanner_error(exc: GitHubSecretRedactionError) -> bool:
    msg = (exc.message or "").lower()
    return any(
        token in msg
        for token in (
            "verification",
            "independent secret sweep",
            "timed out",
            "maximum scan",
            "invalid scan",
        )
    )


def _is_non_retryable_storage_error(exc: StorageError) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "path traversal",
            "invalid storage key",
            "symlink",
            "directory",
        )
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _has_excluded_segment(path: str) -> bool:
    parts = path.split("/")
    return any(part in DEFAULT_EXCLUDED_DIR_NAMES for part in parts[:-1])


def _is_excluded_directory_path(path: str) -> bool:
    return any(part in DEFAULT_EXCLUDED_DIR_NAMES for part in path.split("/"))


class BudgetReservation:
    """Single-use budget reservation token preventing double-release or leak."""

    def __init__(
        self,
        coordinator: RetrievalBudgetCoordinator,
        reserved_bytes: int,
        *,
        is_binary: bool = False,
    ) -> None:
        self._coordinator = coordinator
        self.reserved_bytes = reserved_bytes
        self.is_binary = is_binary
        self._state = "active"  # active | committed | released

    async def adjust_actual(self, actual_bytes: int) -> bool:
        return await self._coordinator.adjust_actual(self, actual_bytes)

    async def commit(self) -> bool:
        return await self._coordinator.commit(self)

    async def release(self) -> None:
        await self._coordinator.release(self)


class RetrievalBudgetCoordinator:
    """Coroutine-safe budget reservation capping total files plus independent text/binary byte pools."""

    def __init__(
        self,
        *,
        max_files: int,
        max_bytes: int,
        max_binary_bytes: int | None = None,
    ) -> None:
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.max_binary_bytes = max_binary_bytes if max_binary_bytes is not None else max_bytes
        self.consumed_files = 0
        self.inflight_files = 0
        self.consumed_bytes = 0
        self.inflight_bytes = 0
        self.consumed_binary_bytes = 0
        self.inflight_binary_bytes = 0
        self._condition = asyncio.Condition()

    @property
    def reserved_files(self) -> int:
        return self.consumed_files + self.inflight_files

    @property
    def reserved_bytes(self) -> int:
        return self.consumed_bytes + self.inflight_bytes

    @property
    def reserved_binary_bytes(self) -> int:
        return self.consumed_binary_bytes + self.inflight_binary_bytes

    async def reserve_or_wait(
        self, estimated_bytes: int, *, is_binary: bool = False
    ) -> BudgetReservation | None:
        est = max(0, estimated_bytes)
        async with self._condition:
            while True:
                if self.consumed_files + 1 > self.max_files:
                    return None
                pool_consumed = self.consumed_binary_bytes if is_binary else self.consumed_bytes
                pool_inflight = self.inflight_binary_bytes if is_binary else self.inflight_bytes
                pool_max = self.max_binary_bytes if is_binary else self.max_bytes
                if pool_consumed + est > pool_max:
                    return None
                if (
                    self.consumed_files + self.inflight_files + 1 <= self.max_files
                    and pool_consumed + pool_inflight + est <= pool_max
                ):
                    self.inflight_files += 1
                    if is_binary:
                        self.inflight_binary_bytes += est
                    else:
                        self.inflight_bytes += est
                    return BudgetReservation(self, est, is_binary=is_binary)
                if self.inflight_files <= 0:
                    return None
                await self._condition.wait()

    async def adjust_actual(self, reservation: BudgetReservation, actual_bytes: int) -> bool:
        actual = max(0, actual_bytes)
        async with self._condition:
            if reservation._state != "active":
                return False
            if reservation.is_binary:
                other_inflight = max(0, self.inflight_binary_bytes - reservation.reserved_bytes)
                if self.consumed_binary_bytes + other_inflight + actual > self.max_binary_bytes:
                    reservation._state = "released"
                    self.inflight_files = max(0, self.inflight_files - 1)
                    self.inflight_binary_bytes = other_inflight
                    reservation.reserved_bytes = 0
                    self._condition.notify_all()
                    return False
                self.inflight_binary_bytes = other_inflight + actual
            else:
                other_inflight = max(0, self.inflight_bytes - reservation.reserved_bytes)
                if self.consumed_bytes + other_inflight + actual > self.max_bytes:
                    reservation._state = "released"
                    self.inflight_files = max(0, self.inflight_files - 1)
                    self.inflight_bytes = other_inflight
                    reservation.reserved_bytes = 0
                    self._condition.notify_all()
                    return False
                self.inflight_bytes = other_inflight + actual
            reservation.reserved_bytes = actual
            self._condition.notify_all()
            return True

    async def commit(self, reservation: BudgetReservation) -> bool:
        async with self._condition:
            if reservation._state != "active":
                return reservation._state == "committed"
            reservation._state = "committed"
            self.inflight_files = max(0, self.inflight_files - 1)
            self.consumed_files += 1
            if reservation.is_binary:
                self.inflight_binary_bytes = max(
                    0, self.inflight_binary_bytes - reservation.reserved_bytes
                )
                self.consumed_binary_bytes += reservation.reserved_bytes
            else:
                self.inflight_bytes = max(0, self.inflight_bytes - reservation.reserved_bytes)
                self.consumed_bytes += reservation.reserved_bytes
            self._condition.notify_all()
            return True

    async def release(self, reservation: BudgetReservation) -> None:
        async with self._condition:
            if reservation._state != "active":
                return
            reservation._state = "released"
            self.inflight_files = max(0, self.inflight_files - 1)
            if reservation.is_binary:
                self.inflight_binary_bytes = max(
                    0, self.inflight_binary_bytes - reservation.reserved_bytes
                )
            else:
                self.inflight_bytes = max(0, self.inflight_bytes - reservation.reserved_bytes)
            reservation.reserved_bytes = 0
            self._condition.notify_all()


class GitHubRepositorySyncService:
    """Executes Stage 2A tree discovery and Stage 2B commit-scoped source retrieval + redaction."""

    def __init__(
        self,
        *,
        github_service: GitHubIntegrationService | None = None,
        job_manager: GitHubSyncJobManager | None = None,
        storage: LocalStorageBackend | None = None,
        scanner: IsolatedSecretScannerExecutor | None = None,
        classification_service: Any | None = None,
        dependency_service: Any | None = None,
        vulnerability_service: Any | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.github_service = github_service or GitHubIntegrationService(
            settings=self.settings
        )
        self.job_manager = job_manager or GitHubSyncJobManager()
        self.storage = storage or LocalStorageBackend(self.settings.resolved_storage_path)
        self._scanner = scanner
        self._classification_service = classification_service
        self._dependency_service = dependency_service
        self._vulnerability_service = vulnerability_service

    def _get_classification_service(self):
        if self._classification_service is None:
            from app.github.classification_service import RepositoryClassificationService

            self._classification_service = RepositoryClassificationService(
                job_manager=self.job_manager,
                storage=self.storage,
                settings=self.settings,
            )
        return self._classification_service

    def _get_dependency_service(self):
        if self._dependency_service is None:
            from app.github.dependency_service import RepositoryDependencyService

            self._dependency_service = RepositoryDependencyService(
                job_manager=self.job_manager,
                storage=self.storage,
                settings=self.settings,
            )
        return self._dependency_service

    def _get_vulnerability_service(self):
        if self._vulnerability_service is None:
            from app.github.vulnerability_service import RepositoryVulnerabilityService

            self._vulnerability_service = RepositoryVulnerabilityService(
                job_manager=self.job_manager,
                settings=self.settings,
            )
        return self._vulnerability_service

    def _get_scanner(self) -> IsolatedSecretScannerExecutor:
        if self._scanner is None:
            self._scanner = IsolatedSecretScannerExecutor(
                timeout_seconds=self.settings.github_sync_secret_scanner_timeout_seconds,
                startup_timeout_seconds=self.settings.github_sync_secret_scanner_startup_timeout_seconds,
                max_line_length=self.settings.github_sync_max_scan_line_length,
            )
        return self._scanner

    def close(self) -> None:
        if self._scanner is not None:
            self._scanner.close()

    @staticmethod
    def _build_tree_stats(
        *,
        entries: list[GitHubTreeEntry],
        excluded_entries_count: int,
        tree_truncated: bool,
        truncation_strategy: str,
        is_partial: bool,
        stage_name: str,
        source_retrieved: bool,
    ) -> tuple[int, int, int, int, dict[str, Any]]:
        blobs_discovered = 0
        directories_discovered = 0
        symlinks_detected = 0
        submodules_detected = 0
        extension_counts: Counter[str] = Counter()
        top_level_dirs: set[str] = set()

        for entry in entries:
            clean_path = posixpath.normpath(entry.path.lstrip("/"))
            if clean_path in ("", ".") or clean_path.startswith("../"):
                continue

            if "/" in clean_path:
                top_level_dirs.add(clean_path.split("/", 1)[0])

            if entry.mode == "120000":
                symlinks_detected += 1
            elif entry.mode == "160000" or entry.entry_type == "commit":
                submodules_detected += 1
            elif entry.entry_type == "tree":
                directories_discovered += 1
            elif entry.entry_type == "blob":
                blobs_discovered += 1
                _, ext = posixpath.splitext(clean_path)
                ext_key = ext.lower() if ext else "<no_ext>"
                extension_counts[ext_key] += 1

        summary: dict[str, Any] = {
            "stage": stage_name,
            "files_indexed": False,
            "tech_stack_detected": False,
            "source_retrieved": source_retrieved,
            "is_partial": is_partial,
            "tree_truncated": tree_truncated,
            "truncation_strategy": truncation_strategy,
            "blobs_discovered": blobs_discovered,
            "directories_discovered": directories_discovered,
            "symlinks_detected": symlinks_detected,
            "submodules_detected": submodules_detected,
            "excluded_entries": excluded_entries_count,
            "top_level_directories": sorted(top_level_dirs)[:25],
            "extension_counts": dict(extension_counts.most_common(25)),
        }
        return (
            blobs_discovered,
            directories_discovered,
            symlinks_detected,
            submodules_detected,
            summary,
        )

    def _is_verified_file_reusable(
        self,
        row: GitHubRepositoryFile,
        *,
        expected_blob_sha: str,
        expected_sync_id: uuid.UUID | None = None,
        expected_commit_sha: str | None = None,
    ) -> bool:
        """Constraint 3B: Verify storage object, SHA-256 hash, redaction status & pins."""
        if expected_sync_id is not None and row.sync_id != expected_sync_id:
            return False
        if expected_commit_sha is not None and row.commit_sha != expected_commit_sha:
            return False
        if row.blob_sha != expected_blob_sha:
            return False
        if row.retrieval_status != "retrieved":
            return False
        if row.is_binary:
            if row.redaction_status != "not_applicable":
                return False
            if (
                row.size_bytes == 0
                and row.sanitized_size_bytes == 0
                and row.sanitized_storage_key is None
                and row.sanitized_sha256 == hashlib.sha256(b"").hexdigest()
            ):
                return True
            expected_binary_prefix = f"github_binary_assets/{row.owner_id}/{row.repository_id}/"
            if (
                not row.sanitized_storage_key
                or not row.sanitized_storage_key.startswith(expected_binary_prefix)
                or not row.sanitized_sha256
            ):
                return False
            return self.storage.verify_sha256(row.sanitized_storage_key, row.sanitized_sha256)
        if row.redaction_status not in ("clean", "redacted"):
            return False
        if row.size_bytes == 0 and row.sanitized_size_bytes == 0 and row.sanitized_storage_key is None:
            return True
        if not row.sanitized_storage_key or not row.sanitized_sha256:
            return False
        return self.storage.verify_sha256(row.sanitized_storage_key, row.sanitized_sha256)

    async def execute_claimed_job(
        self,
        *,
        session_factory: sessionmaker[Session],
        job_id: uuid.UUID,
        worker_id: str,
    ) -> GitHubSyncJob | None:
        with session_factory() as db:
            job = db.get(GitHubSyncJob, job_id)
            if job is None or job.status != "processing" or job.worker_id != worker_id:
                return job
            repo = db.get(GitHubRepository, job.repository_id)
            if repo is None or job.cancel_requested:
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )
            repo_id = repo.id
            owner_id = job.owner_id
            full_name = repo.full_name
            sync_mode = job.sync_mode
            job_scope = job.job_scope
            previous_branch = repo.default_branch
            previous_commit_sha = repo.last_synced_commit_sha
            active_sync_id = repo.active_sync_id
            job_started_at = job.started_at
            existing_staging = self.job_manager.get_existing_staging_sync_for_job(db, job_id)
            pinned_branch = existing_staging.branch if existing_staging else None
            pinned_commit_sha = existing_staging.commit_sha if existing_staging else None
            pinned_tree_sha = existing_staging.tree_sha if existing_staging else None
            existing_pipeline_sync = (
                db.scalar(
                    select(GitHubRepositorySync).where(
                        GitHubRepositorySync.job_id == job_id,
                        GitHubRepositorySync.status.in_(("completed", "partially_completed")),
                    )
                )
                if job_scope == "full_pipeline"
                else None
            )
            resumable_pipeline_sync_id = (
                existing_pipeline_sync.id
                if existing_pipeline_sync is not None and active_sync_id == existing_pipeline_sync.id
                else None
            )

        # Classification & Dependency Analysis dispatch BEFORE GitHub client access (zero GitHub HTTP requests)
        if job_scope == "source_classification":
            return await asyncio.to_thread(
                self._get_classification_service().execute_classification_job,
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
            )

        if job_scope == "dependency_analysis":
            return await asyncio.to_thread(
                self._get_dependency_service().execute_dependency_analysis_job,
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
            )

        if job_scope == "vulnerability_scan":
            return await self._get_vulnerability_service().execute_vulnerability_scan_job(
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
            )

        # Resume Stage 2C directly if a crashed full_pipeline job already activated Stage 2B
        if job_scope == "full_pipeline" and resumable_pipeline_sync_id is not None:
            return await asyncio.to_thread(
                self._get_classification_service().execute_classification_job,
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
                pinned_sync_id=resumable_pipeline_sync_id,
                preserve_active_source_on_failure=True,
            )

        client = self.github_service.client

        def _checkpoint(
            phase: str,
            completed: int = 0,
            total: int = 0,
            live_summary: dict[str, Any] | None = None,
        ) -> None:
            with session_factory() as db:
                cancelled = self.job_manager.update_progress(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    phase=phase,
                    completed=completed,
                    total=total,
                    live_summary=live_summary,
                )
            if cancelled:
                raise _CancelledSyncError()

        activated_pipeline_sync_id: uuid.UUID | None = None
        try:
            _checkpoint("discovering", 0, 2)
            remote_repo: GitHubRemoteRepoRecord = (
                await self.github_service.run_with_token_session_factory(
                    session_factory,
                    owner_id,
                    lambda token: client.get_repository(
                        access_token=token,
                        full_name=full_name,
                    ),
                )
            )

            # Constraint 3F: Retried jobs MUST reuse their originally pinned commit & tree SHA
            if pinned_commit_sha and pinned_tree_sha and pinned_branch:
                target_branch = pinned_branch
                target_commit_sha = pinned_commit_sha
                target_tree_sha = pinned_tree_sha
                is_empty_repo = False
            else:
                target_branch = remote_repo.default_branch or previous_branch
                _checkpoint("discovering", 1, 2)
                try:
                    branch_head = await self.github_service.run_with_token_session_factory(
                        session_factory,
                        owner_id,
                        lambda token: client.get_branch_head(
                            access_token=token,
                            full_name=remote_repo.full_name,
                            branch=target_branch,
                        ),
                    )
                    target_branch = branch_head.branch
                    target_commit_sha = branch_head.commit_sha
                    target_tree_sha = branch_head.tree_sha
                    is_empty_repo = False
                except GitHubEmptyRepositoryError:
                    target_commit_sha = None
                    target_tree_sha = None
                    is_empty_repo = True

            if is_empty_repo:
                staging_sync_id: uuid.UUID | None = None
                if job_scope != "tree_discovery":
                    with session_factory() as db:
                        staging = self.job_manager.get_or_create_staging_sync(
                            db,
                            job_id=job_id,
                            repository_id=repo_id,
                            owner_id=owner_id,
                            branch=target_branch,
                            commit_sha=None,
                            previous_commit_sha=previous_commit_sha,
                            tree_sha=None,
                            sync_mode=sync_mode,
                            sync_scope=job_scope,
                            started_at=job_started_at,
                        )
                        staging_sync_id = staging.id

                _, _, _, _, summary = self._build_tree_stats(
                    entries=[],
                    excluded_entries_count=0,
                    tree_truncated=False,
                    truncation_strategy="empty_repo",
                    is_partial=False,
                    stage_name=job_scope,
                    source_retrieved=(job_scope != "tree_discovery"),
                )
                if job_scope != "tree_discovery":
                    summary.update(
                        {
                            "files_retrieved": 0,
                            "files_clean": 0,
                            "files_redacted": 0,
                            "binary_assets_processed": 0,
                            "files_skipped": 0,
                            "files_rejected_policy": 0,
                            "files_failed": 0,
                            "files_quarantined": 0,
                            "files_retrying": 0,
                            "files_remaining": 0,
                            "secrets_redacted_total": 0,
                            "sanitized_bytes_persisted": 0,
                        }
                    )
                discovery = TreeDiscoveryResult(
                    branch=target_branch,
                    commit_sha=None,
                    tree_sha=None,
                    sync_mode=sync_mode,
                    sync_scope=job_scope,
                    is_partial=False,
                    tree_truncated=False,
                    truncation_strategy="empty_repo",
                    files_discovered=0,
                    directories_discovered=0,
                    symlinks_detected=0,
                    submodules_detected=0,
                    excluded_entries_count=0,
                    partial_reasons=[],
                    sync_summary=summary,
                )
                with session_factory() as db:
                    finalized = self.job_manager.finalize_sync_success(
                        db,
                        job_id=job_id,
                        worker_id=worker_id,
                        remote_repo=remote_repo,
                        discovery=discovery,
                        staging_sync_id=staging_sync_id,
                        keep_job_active=(job_scope == "full_pipeline"),
                    )
                if (
                    job_scope == "full_pipeline"
                    and staging_sync_id is not None
                    and finalized.status == "processing"
                ):
                    return await self._run_pipeline_classification(
                        session_factory=session_factory,
                        job_id=job_id,
                        worker_id=worker_id,
                        pinned_sync_id=staging_sync_id,
                    )
                return finalized

            assert target_tree_sha is not None
            assert target_commit_sha is not None

            _checkpoint("discovering", 0, 1)
            recursive_tree = await self.github_service.run_with_token_session_factory(
                session_factory,
                owner_id,
                lambda token: client.get_git_tree(
                    access_token=token,
                    full_name=remote_repo.full_name,
                    tree_sha=target_tree_sha,
                    recursive=True,
                ),
            )

            max_entries = self.settings.github_sync_max_tree_entries
            max_requests = self.settings.github_sync_max_tree_requests

            if not recursive_tree.truncated and len(recursive_tree.entries) <= max_entries:
                kept_entries: list[GitHubTreeEntry] = []
                excluded_count = 0
                for entry in recursive_tree.entries:
                    if _has_excluded_segment(entry.path) or (
                        entry.entry_type == "tree" and _is_excluded_directory_path(entry.path)
                    ):
                        excluded_count += 1
                    else:
                        kept_entries.append(entry)

                tree_partial = False
                tree_truncated = False
                strategy = "recursive"
                partial_reasons: list[str] = []
            else:
                kept_entries, excluded_count, bfs_partial = await self._bfs_walk_tree(
                    session_factory=session_factory,
                    owner_id=owner_id,
                    full_name=remote_repo.full_name,
                    root_tree_sha=target_tree_sha,
                    max_entries=max_entries,
                    max_requests=max_requests,
                    checkpoint=_checkpoint,
                )
                tree_partial = bool(bfs_partial)
                tree_truncated = bool(recursive_tree.truncated or bfs_partial)
                strategy = "bfs_fallback"
                partial_reasons = ["GIT_TREE_TRUNCATED"] if tree_partial else []

            (
                blobs_discovered,
                directories_discovered,
                symlinks_detected,
                submodules_detected,
                summary,
            ) = self._build_tree_stats(
                entries=kept_entries,
                excluded_entries_count=excluded_count,
                tree_truncated=tree_truncated,
                truncation_strategy=strategy,
                is_partial=tree_partial,
                stage_name=job_scope,
                source_retrieved=False,
            )

            # Stage 2A compatibility branch: stop cleanly after tree discovery
            if job_scope == "tree_discovery":
                discovery = TreeDiscoveryResult(
                    branch=target_branch,
                    commit_sha=target_commit_sha,
                    tree_sha=target_tree_sha,
                    sync_mode=sync_mode,
                    sync_scope="tree_discovery",
                    is_partial=tree_partial,
                    tree_truncated=tree_truncated,
                    truncation_strategy=strategy,
                    files_discovered=blobs_discovered,
                    directories_discovered=directories_discovered,
                    symlinks_detected=symlinks_detected,
                    submodules_detected=submodules_detected,
                    excluded_entries_count=excluded_count,
                    partial_reasons=partial_reasons,
                    sync_summary=summary,
                )
                with session_factory() as db:
                    return self.job_manager.finalize_sync_success(
                        db,
                        job_id=job_id,
                        worker_id=worker_id,
                        remote_repo=remote_repo,
                        discovery=discovery,
                        staging_sync_id=None,
                    )

            # Stage 2B: Create or resume commit-scoped staging snapshot
            with session_factory() as db:
                staging = self.job_manager.get_or_create_staging_sync(
                    db,
                    job_id=job_id,
                    repository_id=repo_id,
                    owner_id=owner_id,
                    branch=target_branch,
                    commit_sha=target_commit_sha,
                    previous_commit_sha=previous_commit_sha,
                    tree_sha=target_tree_sha,
                    sync_mode=sync_mode,
                    sync_scope="source_retrieval",
                    started_at=job_started_at,
                )
                staging_sync_id = staging.id

            # Classify eligibility pre-fetch and load staged/active verification maps
            skipped_records: list[StagedFileRecord] = []
            eligible_items: list[tuple[GitHubTreeEntry, EligibilityDecision]] = []
            invalid_paths_count = 0
            for entry in kept_entries:
                if entry.entry_type == "tree":
                    continue
                decision = evaluate_pre_fetch_eligibility(
                    entry,
                    max_file_bytes=self.settings.github_sync_max_file_bytes,
                    retrieve_lockfiles=self.settings.github_sync_retrieve_lockfiles,
                    max_lockfile_bytes=self.settings.github_sync_max_lockfile_bytes,
                    retrieve_binary_assets=self.settings.github_sync_retrieve_binary_assets,
                    max_binary_bytes=self.settings.github_sync_max_binary_bytes,
                )
                if not decision.eligible:
                    if decision.normalized_path is None:
                        invalid_paths_count += 1
                        continue
                    skipped_records.append(
                        StagedFileRecord(
                            path=decision.normalized_path,
                            git_mode=entry.mode,
                            blob_sha=entry.sha,
                            size_bytes=entry.size or 0,
                            sanitized_size_bytes=None,
                            is_binary=decision.is_binary,
                            is_symlink=decision.is_symlink,
                            is_submodule=decision.is_submodule,
                            encoding=None,
                            retrieval_status="skipped",
                            redaction_status=decision.redaction_status,
                            skip_reason=decision.skip_reason,
                            sanitized_storage_key=None,
                            sanitized_sha256=None,
                            redactions_count=0,
                            redaction_findings=[],
                        )
                    )
                else:
                    eligible_items.append((entry, decision))

            eligible_items.sort(key=lambda pair: (pair[1].priority_tier, pair[1].normalized_path.lower()))  # type: ignore[union-attr]

            with session_factory() as db:
                staged_by_path = {
                    row.path: row
                    for row in db.scalars(
                        select(GitHubRepositoryFile).where(
                            GitHubRepositoryFile.sync_id == staging_sync_id
                        )
                    ).all()
                }
                active_by_path: dict[str, GitHubRepositoryFile] = {}
                if active_sync_id is not None and sync_mode != "force_full":
                    active_by_path = {
                        row.path: row
                        for row in db.scalars(
                            select(GitHubRepositoryFile).where(
                                GitHubRepositoryFile.sync_id == active_sync_id
                            )
                        ).all()
                    }

            budget = RetrievalBudgetCoordinator(
                max_files=self.settings.github_sync_max_fetch_files,
                max_bytes=self.settings.github_sync_max_total_source_bytes,
                max_binary_bytes=self.settings.github_sync_max_total_binary_bytes,
            )
            semaphore = asyncio.Semaphore(self.settings.github_sync_blob_concurrency)
            budget_hit = False

            to_process: list[tuple[GitHubTreeEntry, EligibilityDecision]] = []
            reused_staged_rows: list[GitHubRepositoryFile] = []
            carried_over_records: list[StagedFileRecord] = []

            for entry, decision in eligible_items:
                path = decision.normalized_path
                assert path is not None
                staged_row = staged_by_path.get(path)
                if (
                    staged_row is not None
                    and staged_row.is_binary == decision.is_binary
                    and self._is_verified_file_reusable(
                        staged_row,
                        expected_blob_sha=entry.sha,
                        expected_sync_id=staging_sync_id,
                        expected_commit_sha=target_commit_sha,
                    )
                ):
                    staged_res = await budget.reserve_or_wait(
                        staged_row.size_bytes, is_binary=decision.is_binary
                    )
                    if staged_res is not None:
                        await staged_res.commit()
                    reused_staged_rows.append(staged_row)
                    continue

                active_row = active_by_path.get(path)
                if (
                    active_row is not None
                    and active_row.is_binary == decision.is_binary
                    and self._is_verified_file_reusable(
                        active_row,
                        expected_blob_sha=entry.sha,
                    )
                ):
                    carried_res = await budget.reserve_or_wait(
                        active_row.size_bytes, is_binary=decision.is_binary
                    )
                    if carried_res is None:
                        budget_hit = True
                        skipped_records.append(
                            StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=entry.size or 0,
                                sanitized_size_bytes=None,
                                is_binary=decision.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="skipped",
                                redaction_status="not_applicable",
                                skip_reason="budget_limit",
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                            )
                        )
                    else:
                        await carried_res.commit()
                        carried_over_records.append(
                            StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=active_row.size_bytes,
                                sanitized_size_bytes=active_row.sanitized_size_bytes,
                                is_binary=active_row.is_binary,
                                is_symlink=active_row.is_symlink,
                                is_submodule=active_row.is_submodule,
                                encoding=active_row.encoding,
                                retrieval_status="retrieved",
                                redaction_status=active_row.redaction_status,
                                skip_reason=None,
                                sanitized_storage_key=active_row.sanitized_storage_key,
                                sanitized_sha256=active_row.sanitized_sha256,
                                redactions_count=active_row.redactions_count,
                                redaction_findings=list(active_row.redaction_findings or []),
                            )
                        )
                    continue

                to_process.append((entry, decision))

            # Flush pre-skipped & carried-over metadata into staging in short batches
            for i in range(0, len(skipped_records), 100):
                with session_factory() as db:
                    self.job_manager.upsert_staged_files_batch(
                        db,
                        sync_id=staging_sync_id,
                        repository_id=repo_id,
                        owner_id=owner_id,
                        commit_sha=target_commit_sha,
                        records=skipped_records[i : i + 100],
                    )
            for i in range(0, len(carried_over_records), 100):
                with session_factory() as db:
                    self.job_manager.upsert_staged_files_batch(
                        db,
                        sync_id=staging_sync_id,
                        repository_id=repo_id,
                        owner_id=owner_id,
                        commit_sha=target_commit_sha,
                        records=carried_over_records[i : i + 100],
                    )

            reused_staged_count = len(reused_staged_rows)
            total_blobs_to_process = len(to_process) + reused_staged_count + len(carried_over_records)
            processed_so_far = reused_staged_count + len(carried_over_records)

            live_counts: dict[str, int] = {
                "blobs_discovered": blobs_discovered,
                "files_retrieved": reused_staged_count + len(carried_over_records),
                "files_clean": (
                    sum(1 for r in reused_staged_rows if r.redaction_status == "clean")
                    + sum(1 for r in carried_over_records if r.redaction_status == "clean")
                ),
                "files_redacted": (
                    sum(1 for r in reused_staged_rows if r.redaction_status == "redacted")
                    + sum(1 for r in carried_over_records if r.redaction_status == "redacted")
                ),
                "binary_assets_processed": (
                    sum(1 for r in reused_staged_rows if r.is_binary)
                    + sum(1 for r in carried_over_records if r.is_binary)
                ),
                "files_skipped": len(skipped_records),
                "files_failed": 0,
                "files_quarantined": 0,
                "files_retrying": 0,
                "files_remaining": len(to_process),
            }
            last_retry_checkpoint = 0.0

            def _snapshot_live_summary() -> dict[str, int]:
                snap = dict(live_counts)
                snap["files_rejected_policy"] = snap["files_skipped"]
                snap["files_remaining"] = max(0, total_blobs_to_process - processed_so_far)
                return snap

            def _maybe_emit_retry_checkpoint() -> None:
                nonlocal last_retry_checkpoint
                now_mono = time.monotonic()
                if now_mono - last_retry_checkpoint < 0.4:
                    return
                last_retry_checkpoint = now_mono
                _checkpoint(
                    "retrying",
                    processed_so_far,
                    total_blobs_to_process,
                    live_summary=_snapshot_live_summary(),
                )

            async def _fetch_and_redact_one(
                entry: GitHubTreeEntry,
                decision: EligibilityDecision,
            ) -> StagedFileRecord:
                nonlocal budget_hit
                path = decision.normalized_path
                assert path is not None
                est_bytes = entry.size or 0
                effective_max_bytes = (
                    decision.max_bytes
                    if decision.max_bytes is not None
                    else (
                        self.settings.github_sync_max_binary_bytes
                        if decision.is_binary
                        else self.settings.github_sync_max_file_bytes
                    )
                )
                reservation = await budget.reserve_or_wait(
                    est_bytes, is_binary=decision.is_binary
                )
                if reservation is None:
                    budget_hit = True
                    return StagedFileRecord(
                        path=path,
                        git_mode=entry.mode,
                        blob_sha=entry.sha,
                        size_bytes=est_bytes,
                        sanitized_size_bytes=None,
                        is_binary=decision.is_binary,
                        is_symlink=False,
                        is_submodule=False,
                        encoding=None,
                        retrieval_status="skipped",
                        redaction_status="not_applicable",
                        skip_reason="budget_limit",
                        sanitized_storage_key=None,
                        sanitized_sha256=None,
                        redactions_count=0,
                        redaction_findings=[],
                    )

                try:
                    async with semaphore:
                        try:
                            blob = await self.github_service.run_with_token_session_factory(
                                session_factory,
                                owner_id,
                                lambda token: client.get_git_blob_bounded(
                                    access_token=token,
                                    full_name=remote_repo.full_name,
                                    blob_sha=entry.sha,
                                    max_file_bytes=effective_max_bytes,
                                ),
                            )
                        except GitHubBlobTooLargeError:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=est_bytes,
                                sanitized_size_bytes=None,
                                is_binary=decision.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="skipped",
                                redaction_status="not_applicable",
                                skip_reason="oversize",
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                            )
                        except GitHubResourceNotFoundError:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=est_bytes,
                                sanitized_size_bytes=None,
                                is_binary=decision.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="failed",
                                redaction_status="not_applicable",
                                skip_reason=None,
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                                error_code="BLOB_UNAVAILABLE",
                                error_message="Git blob could not be retrieved from pinned repository tree.",
                            )

                        actual_raw_len = len(blob.content_bytes)
                        if blob.sha and entry.sha and blob.sha != entry.sha:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=decision.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="failed",
                                redaction_status="not_applicable",
                                skip_reason=None,
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                                error_code="BINARY_INTEGRITY_MISMATCH",
                                error_message="Retrieved Git blob SHA did not match pinned tree entry.",
                            )

                        if not await reservation.adjust_actual(actual_raw_len):
                            budget_hit = True
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=decision.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="skipped",
                                redaction_status="not_applicable",
                                skip_reason="budget_limit",
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                            )

                        async def _save_with_retry(target_key: str, data: bytes) -> str:
                            max_storage_retries = 2
                            attempt = 0
                            while True:
                                try:
                                    return await asyncio.to_thread(
                                        self.storage.save_bytes_atomic,
                                        target_key,
                                        data,
                                    )
                                except StorageError as exc:
                                    if _is_non_retryable_storage_error(exc) or attempt >= max_storage_retries:
                                        raise
                                    attempt += 1
                                    live_counts["files_retrying"] += 1
                                    _maybe_emit_retry_checkpoint()
                                    try:
                                        await asyncio.sleep(
                                            (0.2 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.25)
                                        )
                                    finally:
                                        live_counts["files_retrying"] = max(
                                            0, live_counts["files_retrying"] - 1
                                        )

                        # Binary assets bypass text decoding, secret redaction, and dependency/text preview
                        if decision.is_binary:
                            if _BINARY_PLAINTEXT_KEY_RE.search(blob.content_bytes[:65_536]):
                                return StagedFileRecord(
                                    path=path,
                                    git_mode=entry.mode,
                                    blob_sha=entry.sha,
                                    size_bytes=actual_raw_len,
                                    sanitized_size_bytes=None,
                                    is_binary=True,
                                    is_symlink=False,
                                    is_submodule=False,
                                    encoding=None,
                                    retrieval_status="failed",
                                    redaction_status="quarantined",
                                    skip_reason=None,
                                    sanitized_storage_key=None,
                                    sanitized_sha256=None,
                                    redactions_count=0,
                                    redaction_findings=[],
                                    error_code="SECRET_REDACTION_FAILED",
                                    error_message="Binary asset header contained exposed private key material and was quarantined.",
                                )

                            if actual_raw_len == 0:
                                await reservation.commit()
                                return StagedFileRecord(
                                    path=path,
                                    git_mode=entry.mode,
                                    blob_sha=entry.sha,
                                    size_bytes=0,
                                    sanitized_size_bytes=0,
                                    is_binary=True,
                                    is_symlink=False,
                                    is_submodule=False,
                                    encoding=None,
                                    retrieval_status="retrieved",
                                    redaction_status="not_applicable",
                                    skip_reason=None,
                                    sanitized_storage_key=None,
                                    sanitized_sha256=hashlib.sha256(b"").hexdigest(),
                                    redactions_count=0,
                                    redaction_findings=[],
                                )

                            binary_sha = hashlib.sha256(blob.content_bytes).hexdigest()
                            binary_key = (
                                f"github_binary_assets/{owner_id}/{repo_id}/"
                                f"{entry.sha}_{binary_sha[:16]}.bin"
                            )
                            try:
                                stored_binary_key = await _save_with_retry(
                                    binary_key, blob.content_bytes
                                )
                            except StorageError:
                                return StagedFileRecord(
                                    path=path,
                                    git_mode=entry.mode,
                                    blob_sha=entry.sha,
                                    size_bytes=actual_raw_len,
                                    sanitized_size_bytes=None,
                                    is_binary=True,
                                    is_symlink=False,
                                    is_submodule=False,
                                    encoding=None,
                                    retrieval_status="failed",
                                    redaction_status="not_applicable",
                                    skip_reason=None,
                                    sanitized_storage_key=None,
                                    sanitized_sha256=None,
                                    redactions_count=0,
                                    redaction_findings=[],
                                    error_code="SANITIZED_STORAGE_WRITE_FAILED",
                                    error_message="Failed to persist repository binary asset.",
                                )

                            if not self.storage.verify_sha256(stored_binary_key, binary_sha):
                                return StagedFileRecord(
                                    path=path,
                                    git_mode=entry.mode,
                                    blob_sha=entry.sha,
                                    size_bytes=actual_raw_len,
                                    sanitized_size_bytes=None,
                                    is_binary=True,
                                    is_symlink=False,
                                    is_submodule=False,
                                    encoding=None,
                                    retrieval_status="failed",
                                    redaction_status="not_applicable",
                                    skip_reason=None,
                                    sanitized_storage_key=None,
                                    sanitized_sha256=None,
                                    redactions_count=0,
                                    redaction_findings=[],
                                    error_code="BINARY_INTEGRITY_MISMATCH",
                                    error_message="Stored binary asset failed post-write SHA-256 verification.",
                                )

                            await reservation.commit()
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=actual_raw_len,
                                is_binary=True,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="retrieved",
                                redaction_status="not_applicable",
                                skip_reason=None,
                                sanitized_storage_key=stored_binary_key,
                                sanitized_sha256=binary_sha,
                                redactions_count=0,
                                redaction_findings=[],
                            )

                        decoded = strict_decode_text_bytes(blob.content_bytes)
                        if not decoded.ok or decoded.text is None:
                            is_disguised_bin = bool(decoded.is_binary)
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=is_disguised_bin,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="failed",
                                redaction_status="not_applicable",
                                skip_reason=None,
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                                error_code=(
                                    "BINARY_IN_TEXT_FILE"
                                    if is_disguised_bin
                                    else "UNSUPPORTED_ENCODING"
                                ),
                                error_message=(
                                    "Text source path contained raw binary or NUL bytes."
                                    if is_disguised_bin
                                    else "Source file uses an unsupported or corrupt text encoding."
                                ),
                            )

                        # Retry transient scanner child-process failures; fail closed immediately on leak verification
                        scan_outcome = None
                        max_scanner_retries = 2
                        scan_attempt = 0
                        while True:
                            try:
                                scan_outcome = await asyncio.to_thread(
                                    self._get_scanner().scan_and_verify,
                                    decoded.text,
                                )
                                break
                            except GitHubSecretRedactionError as exc:
                                if (
                                    _is_non_retryable_scanner_error(exc)
                                    or scan_attempt >= max_scanner_retries
                                ):
                                    return StagedFileRecord(
                                        path=path,
                                        git_mode=entry.mode,
                                        blob_sha=entry.sha,
                                        size_bytes=actual_raw_len,
                                        sanitized_size_bytes=None,
                                        is_binary=False,
                                        is_symlink=False,
                                        is_submodule=False,
                                        encoding=decoded.encoding,
                                        retrieval_status="failed",
                                        redaction_status="quarantined",
                                        skip_reason=None,
                                        sanitized_storage_key=None,
                                        sanitized_sha256=None,
                                        redactions_count=0,
                                        redaction_findings=[],
                                        error_code="SECRET_REDACTION_FAILED",
                                        error_message="Source file could not be verified secret-free and was quarantined.",
                                    )
                                scan_attempt += 1
                                live_counts["files_retrying"] += 1
                                _maybe_emit_retry_checkpoint()
                                try:
                                    await asyncio.sleep(
                                        (0.25 * (2 ** (scan_attempt - 1))) + random.uniform(0.05, 0.25)
                                    )
                                finally:
                                    live_counts["files_retrying"] = max(
                                        0, live_counts["files_retrying"] - 1
                                    )

                        assert scan_outcome is not None
                        sanitized_bytes = scan_outcome.sanitized_text.encode("utf-8")
                        if not sanitized_bytes:
                            await reservation.commit()
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=0,
                                is_binary=False,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=decoded.encoding,
                                retrieval_status="retrieved",
                                redaction_status=scan_outcome.redaction_status,
                                skip_reason=None,
                                sanitized_storage_key=None,
                                sanitized_sha256=hashlib.sha256(b"").hexdigest(),
                                redactions_count=scan_outcome.redactions_count,
                                redaction_findings=[f.to_dict() for f in scan_outcome.findings],
                            )

                        sanitized_sha = hashlib.sha256(sanitized_bytes).hexdigest()
                        target_key = (
                            f"github_repos/{owner_id}/{repo_id}/"
                            f"{entry.sha}_{sanitized_sha[:16]}.txt"
                        )
                        try:
                            stored_key = await _save_with_retry(target_key, sanitized_bytes)
                        except StorageError:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=False,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=decoded.encoding,
                                retrieval_status="failed",
                                redaction_status=scan_outcome.redaction_status,
                                skip_reason=None,
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=scan_outcome.redactions_count,
                                redaction_findings=[f.to_dict() for f in scan_outcome.findings],
                                error_code="SANITIZED_STORAGE_WRITE_FAILED",
                                error_message="Failed to persist sanitized repository file.",
                            )

                        await reservation.commit()
                        return StagedFileRecord(
                            path=path,
                            git_mode=entry.mode,
                            blob_sha=entry.sha,
                            size_bytes=actual_raw_len,
                            sanitized_size_bytes=len(sanitized_bytes),
                            is_binary=False,
                            is_symlink=False,
                            is_submodule=False,
                            encoding=decoded.encoding,
                            retrieval_status="retrieved",
                            redaction_status=scan_outcome.redaction_status,
                            skip_reason=None,
                            sanitized_storage_key=stored_key,
                            sanitized_sha256=sanitized_sha,
                            redactions_count=scan_outcome.redactions_count,
                            redaction_findings=[f.to_dict() for f in scan_outcome.findings],
                        )
                finally:
                    await reservation.release()

            _checkpoint(
                "retrieving",
                processed_so_far,
                total_blobs_to_process,
                live_summary=_snapshot_live_summary(),
            )

            for batch_start in range(0, len(to_process), _BATCH_COMMIT_SIZE):
                batch = to_process[batch_start : batch_start + _BATCH_COMMIT_SIZE]
                batch_results = await asyncio.gather(
                    *(_fetch_and_redact_one(e, d) for e, d in batch)
                )
                with session_factory() as db:
                    self.job_manager.upsert_staged_files_batch(
                        db,
                        sync_id=staging_sync_id,
                        repository_id=repo_id,
                        owner_id=owner_id,
                        commit_sha=target_commit_sha,
                        records=list(batch_results),
                    )
                for res_rec in batch_results:
                    if res_rec.retrieval_status == "retrieved":
                        live_counts["files_retrieved"] += 1
                        if res_rec.is_binary:
                            live_counts["binary_assets_processed"] += 1
                        elif res_rec.redaction_status == "clean":
                            live_counts["files_clean"] += 1
                        elif res_rec.redaction_status == "redacted":
                            live_counts["files_redacted"] += 1
                    elif res_rec.retrieval_status == "skipped":
                        live_counts["files_skipped"] += 1
                    elif res_rec.retrieval_status == "failed":
                        live_counts["files_failed"] += 1
                        if res_rec.redaction_status == "quarantined":
                            live_counts["files_quarantined"] += 1
                processed_so_far += len(batch)
                _checkpoint(
                    "scanning_and_redacting",
                    processed_so_far,
                    total_blobs_to_process,
                    live_summary=_snapshot_live_summary(),
                )

            _checkpoint(
                "verifying",
                processed_so_far,
                total_blobs_to_process,
                live_summary=_snapshot_live_summary(),
            )

            # Aggregate exact counts from committed staging snapshot before Tx 4 activation
            with session_factory() as db:
                staged_all = list(
                    db.scalars(
                        select(GitHubRepositoryFile).where(
                            GitHubRepositoryFile.sync_id == staging_sync_id
                        )
                    ).all()
                )
                files_retrieved = sum(1 for f in staged_all if f.retrieval_status == "retrieved")
                files_clean = sum(
                    1
                    for f in staged_all
                    if f.retrieval_status == "retrieved"
                    and not f.is_binary
                    and f.redaction_status == "clean"
                )
                files_redacted = sum(
                    1
                    for f in staged_all
                    if f.retrieval_status == "retrieved"
                    and not f.is_binary
                    and f.redaction_status == "redacted"
                )
                binary_assets_processed = sum(
                    1
                    for f in staged_all
                    if f.retrieval_status == "retrieved" and f.is_binary
                )
                files_skipped = sum(1 for f in staged_all if f.retrieval_status == "skipped")
                files_failed = sum(1 for f in staged_all if f.retrieval_status == "failed")
                files_quarantined = sum(1 for f in staged_all if f.redaction_status == "quarantined")
                secrets_redacted_total = sum(f.redactions_count for f in staged_all)
                sanitized_bytes_persisted = sum(
                    int(f.sanitized_size_bytes or 0)
                    for f in staged_all
                    if f.retrieval_status == "retrieved"
                )
                skip_reason_counts = dict(
                    sorted(
                        Counter(
                            f.skip_reason or "unknown"
                            for f in staged_all
                            if f.retrieval_status == "skipped"
                        ).items()
                    )
                )
                failure_reason_counts = dict(
                    sorted(
                        Counter(
                            f.error_code or "UNKNOWN_FAILURE"
                            for f in staged_all
                            if f.retrieval_status == "failed"
                        ).items()
                    )
                )
                quarantine_reason_counts = dict(
                    sorted(
                        Counter(
                            f.error_code or "SECRET_REDACTION_FAILED"
                            for f in staged_all
                            if f.redaction_status == "quarantined"
                        ).items()
                    )
                )

            all_partial_reasons = list(partial_reasons)
            if invalid_paths_count > 0 and "INVALID_GIT_PATH" not in all_partial_reasons:
                all_partial_reasons.append("INVALID_GIT_PATH")
            if (
                failure_reason_counts.get("UNSUPPORTED_ENCODING", 0) > 0
                and "UNSUPPORTED_ENCODING" not in all_partial_reasons
            ):
                all_partial_reasons.append("UNSUPPORTED_ENCODING")
            if budget_hit and "RETRIEVAL_BUDGET_REACHED" not in all_partial_reasons:
                all_partial_reasons.append("RETRIEVAL_BUDGET_REACHED")
            if (files_quarantined > 0 or files_failed > 0) and (
                "FILES_QUARANTINED_OR_FAILED" not in all_partial_reasons
            ):
                all_partial_reasons.append("FILES_QUARANTINED_OR_FAILED")
            is_partial = bool(tree_partial or all_partial_reasons)

            summary.update(
                {
                    "stage": "source_retrieval",
                    "source_retrieved": True,
                    "is_partial": is_partial,
                    "partial_reasons": all_partial_reasons,
                    "files_retrieved": files_retrieved,
                    "files_clean": files_clean,
                    "files_redacted": files_redacted,
                    "binary_assets_processed": binary_assets_processed,
                    "files_skipped": files_skipped,
                    "files_rejected_policy": files_skipped,
                    "files_failed": files_failed,
                    "files_quarantined": files_quarantined,
                    "files_retrying": 0,
                    "files_remaining": 0,
                    "secrets_redacted_total": secrets_redacted_total,
                    "sanitized_bytes_persisted": sanitized_bytes_persisted,
                    "invalid_paths_rejected": invalid_paths_count,
                    "skip_reason_counts": skip_reason_counts,
                    "failure_reason_counts": failure_reason_counts,
                    "quarantine_reason_counts": quarantine_reason_counts,
                }
            )
            _checkpoint(
                "finalizing",
                processed_so_far,
                total_blobs_to_process,
                live_summary=summary,
            )
            discovery = TreeDiscoveryResult(
                branch=target_branch,
                commit_sha=target_commit_sha,
                tree_sha=target_tree_sha,
                sync_mode=sync_mode,
                sync_scope="source_retrieval",
                is_partial=is_partial,
                tree_truncated=tree_truncated,
                truncation_strategy=strategy,
                files_discovered=blobs_discovered,
                directories_discovered=directories_discovered,
                symlinks_detected=symlinks_detected,
                submodules_detected=submodules_detected,
                excluded_entries_count=excluded_count,
                files_retrieved=files_retrieved,
                files_skipped=files_skipped,
                files_failed=files_failed,
                files_quarantined=files_quarantined,
                secrets_redacted_total=secrets_redacted_total,
                sanitized_bytes_persisted=sanitized_bytes_persisted,
                partial_reasons=all_partial_reasons,
                sync_summary=summary,
            )

            with session_factory() as db:
                finalized = self.job_manager.finalize_sync_success(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    remote_repo=remote_repo,
                    discovery=discovery,
                    staging_sync_id=staging_sync_id,
                    keep_job_active=(job_scope == "full_pipeline"),
                )
            if job_scope == "full_pipeline" and finalized.status == "processing":
                activated_pipeline_sync_id = staging_sync_id
            else:
                return finalized

        except _CancelledSyncError:
            with session_factory() as db:
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )

        except (GitHubReconnectRequiredError, GitHubNotConnectedError) as exc:
            with session_factory() as db:
                return self.job_manager.record_terminal_failure(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    target_repo_status="requires_resync",
                    mark_inaccessible=False,
                )

        except (GitHubPermissionError, GitHubResourceNotFoundError) as exc:
            with session_factory() as db:
                return self.job_manager.record_terminal_failure(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    target_repo_status="requires_resync",
                    mark_inaccessible=True,
                )

        except GitHubRateLimitError as exc:
            with session_factory() as db:
                return self.job_manager.record_transient_failure(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    retry_after_seconds=exc.retry_after_seconds,
                )

        except GitHubUpstreamError as exc:
            if exc.status_code in (502, 503, 504):
                with session_factory() as db:
                    return self.job_manager.record_transient_failure(
                        db,
                        job_id=job_id,
                        worker_id=worker_id,
                        error_code=exc.code,
                        error_message=exc.message,
                    )
            with session_factory() as db:
                return self.job_manager.record_terminal_failure(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    target_repo_status="failed",
                )

        except Exception as exc:
            logger.warning(
                "GitHub sync job %s failed unexpectedly: %s",
                job_id,
                redact_github_secrets(type(exc).__name__),
            )
            with session_factory() as db:
                return self.job_manager.record_terminal_failure(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code="GITHUB_SYNC_UNEXPECTED_ERROR",
                    error_message="Unexpected internal failure during GitHub repository synchronization.",
                    target_repo_status="failed",
                )

        if activated_pipeline_sync_id is not None:
            return await self._run_pipeline_classification(
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
                pinned_sync_id=activated_pipeline_sync_id,
            )
        return None

    async def _run_pipeline_classification(
        self,
        *,
        session_factory: sessionmaker[Session],
        job_id: uuid.UUID,
        worker_id: str,
        pinned_sync_id: uuid.UUID,
    ) -> GitHubSyncJob | None:
        cls_service = self._get_classification_service()
        try:
            return await asyncio.to_thread(
                cls_service.execute_classification_job,
                session_factory=session_factory,
                job_id=job_id,
                worker_id=worker_id,
                pinned_sync_id=pinned_sync_id,
                preserve_active_source_on_failure=True,
            )
        except Exception as exc:
            logger.warning(
                "GitHub full_pipeline classification phase failed on job %s: %s",
                job_id,
                redact_github_secrets(type(exc).__name__),
            )
            with session_factory() as db:
                return cls_service._record_classification_failure_preserving_snapshot(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code="GITHUB_CLASSIFICATION_FAILED",
                    error_message="Repository source classification failed; active source snapshot preserved.",
                    preserve_snapshot=True,
                )

    async def _bfs_walk_tree(
        self,
        *,
        session_factory: sessionmaker[Session],
        owner_id: uuid.UUID,
        full_name: str,
        root_tree_sha: str,
        max_entries: int,
        max_requests: int,
        checkpoint,
    ) -> tuple[list[GitHubTreeEntry], int, bool]:
        client = self.github_service.client
        kept: list[GitHubTreeEntry] = []
        excluded_count = 0
        queue: deque[tuple[str, str]] = deque([(root_tree_sha, "")])
        requests_used = 0
        hit_cap = False

        while queue:
            if requests_used >= max_requests or len(kept) >= max_entries:
                hit_cap = True
                break

            subtree_sha, prefix = queue.popleft()
            requests_used += 1
            checkpoint("discovering", requests_used, max_requests)

            subtree = await self.github_service.run_with_token_session_factory(
                session_factory,
                owner_id,
                lambda token, sha=subtree_sha: client.get_git_tree(
                    access_token=token,
                    full_name=full_name,
                    tree_sha=sha,
                    recursive=False,
                ),
            )

            for raw_entry in subtree.entries:
                full_path = f"{prefix}/{raw_entry.path}" if prefix else raw_entry.path
                entry = GitHubTreeEntry(
                    path=full_path,
                    mode=raw_entry.mode,
                    entry_type=raw_entry.entry_type,
                    sha=raw_entry.sha,
                    size=raw_entry.size,
                )
                if raw_entry.entry_type == "tree":
                    if _is_excluded_directory_path(full_path):
                        excluded_count += 1
                        continue
                    if len(kept) >= max_entries:
                        hit_cap = True
                        break
                    kept.append(entry)
                    queue.append((raw_entry.sha, full_path))
                else:
                    if _has_excluded_segment(full_path):
                        excluded_count += 1
                        continue
                    if len(kept) >= max_entries:
                        hit_cap = True
                        break
                    kept.append(entry)

        return kept, excluded_count, hit_cap or bool(queue)
