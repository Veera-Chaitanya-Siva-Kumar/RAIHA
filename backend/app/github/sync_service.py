"""Stage 2A tree discovery + Stage 2B secure source retrieval & secret redaction pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import posixpath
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
    ) -> None:
        self._coordinator = coordinator
        self.reserved_bytes = reserved_bytes
        self._state = "active"  # active | committed | released

    async def adjust_actual(self, actual_bytes: int) -> bool:
        return await self._coordinator.adjust_actual(self, actual_bytes)

    async def commit(self) -> bool:
        return await self._coordinator.commit(self)

    async def release(self) -> None:
        await self._coordinator.release(self)


class RetrievalBudgetCoordinator:
    """Coroutine-safe budget reservation preventing concurrent downloads from exceeding caps."""

    def __init__(self, *, max_files: int, max_bytes: int) -> None:
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.consumed_files = 0
        self.inflight_files = 0
        self.consumed_bytes = 0
        self.inflight_bytes = 0
        self._condition = asyncio.Condition()

    @property
    def reserved_files(self) -> int:
        return self.consumed_files + self.inflight_files

    @property
    def reserved_bytes(self) -> int:
        return self.consumed_bytes + self.inflight_bytes

    async def reserve_or_wait(self, estimated_bytes: int) -> BudgetReservation | None:
        est = max(0, estimated_bytes)
        async with self._condition:
            while True:
                if self.consumed_files + 1 > self.max_files:
                    return None
                if self.consumed_bytes + est > self.max_bytes:
                    return None
                if (
                    self.consumed_files + self.inflight_files + 1 <= self.max_files
                    and self.consumed_bytes + self.inflight_bytes + est <= self.max_bytes
                ):
                    self.inflight_files += 1
                    self.inflight_bytes += est
                    return BudgetReservation(self, est)
                if self.inflight_files <= 0:
                    return None
                await self._condition.wait()

    async def adjust_actual(self, reservation: BudgetReservation, actual_bytes: int) -> bool:
        actual = max(0, actual_bytes)
        async with self._condition:
            if reservation._state != "active":
                return False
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
            self.inflight_bytes = max(0, self.inflight_bytes - reservation.reserved_bytes)
            self.consumed_files += 1
            self.consumed_bytes += reservation.reserved_bytes
            self._condition.notify_all()
            return True

    async def release(self, reservation: BudgetReservation) -> None:
        async with self._condition:
            if reservation._state != "active":
                return
            reservation._state = "released"
            self.inflight_files = max(0, self.inflight_files - 1)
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

    def _get_classification_service(self):
        if self._classification_service is None:
            from app.github.classification_service import RepositoryClassificationService

            self._classification_service = RepositoryClassificationService(
                job_manager=self.job_manager,
                storage=self.storage,
                settings=self.settings,
            )
        return self._classification_service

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

        # Classification-only dispatch BEFORE GitHub client access (zero GitHub HTTP requests)
        if job_scope == "source_classification":
            return await asyncio.to_thread(
                self._get_classification_service().execute_classification_job,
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

        def _checkpoint(phase: str, completed: int = 0, total: int = 0) -> None:
            with session_factory() as db:
                cancelled = self.job_manager.update_progress(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    phase=phase,
                    completed=completed,
                    total=total,
                )
            if cancelled:
                raise _CancelledSyncError()

        activated_pipeline_sync_id: uuid.UUID | None = None
        try:
            _checkpoint("fetching_metadata", 0, 2)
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
                _checkpoint("resolving_branch", 1, 2)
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
                            "files_skipped": 0,
                            "files_failed": 0,
                            "files_quarantined": 0,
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
                if job_scope == "full_pipeline" and staging_sync_id is not None:
                    return await self._run_pipeline_classification(
                        session_factory=session_factory,
                        job_id=job_id,
                        worker_id=worker_id,
                        pinned_sync_id=staging_sync_id,
                    )
                return finalized

            assert target_tree_sha is not None
            assert target_commit_sha is not None

            _checkpoint("walking_tree", 0, 1)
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
            for entry in kept_entries:
                if entry.entry_type == "tree":
                    continue
                decision = evaluate_pre_fetch_eligibility(
                    entry,
                    max_file_bytes=self.settings.github_sync_max_file_bytes,
                )
                if not decision.eligible:
                    if decision.normalized_path is None:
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
            )
            semaphore = asyncio.Semaphore(self.settings.github_sync_blob_concurrency)
            budget_hit = False

            to_process: list[tuple[GitHubTreeEntry, EligibilityDecision]] = []
            reused_staged_count = 0
            carried_over_records: list[StagedFileRecord] = []

            for entry, decision in eligible_items:
                path = decision.normalized_path
                assert path is not None
                staged_row = staged_by_path.get(path)
                if staged_row is not None and self._is_verified_file_reusable(
                    staged_row,
                    expected_blob_sha=entry.sha,
                    expected_sync_id=staging_sync_id,
                    expected_commit_sha=target_commit_sha,
                ):
                    staged_res = await budget.reserve_or_wait(staged_row.size_bytes)
                    if staged_res is not None:
                        await staged_res.commit()
                    reused_staged_count += 1
                    continue

                active_row = active_by_path.get(path)
                if active_row is not None and self._is_verified_file_reusable(
                    active_row,
                    expected_blob_sha=entry.sha,
                ):
                    carried_res = await budget.reserve_or_wait(active_row.size_bytes)
                    if carried_res is None:
                        budget_hit = True
                        skipped_records.append(
                            StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=entry.size or 0,
                                sanitized_size_bytes=None,
                                is_binary=False,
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

            async def _fetch_and_redact_one(
                entry: GitHubTreeEntry,
                decision: EligibilityDecision,
            ) -> StagedFileRecord:
                nonlocal budget_hit
                path = decision.normalized_path
                assert path is not None
                est_bytes = entry.size or 0
                reservation = await budget.reserve_or_wait(est_bytes)
                if reservation is None:
                    budget_hit = True
                    return StagedFileRecord(
                        path=path,
                        git_mode=entry.mode,
                        blob_sha=entry.sha,
                        size_bytes=est_bytes,
                        sanitized_size_bytes=None,
                        is_binary=False,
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
                                    max_file_bytes=self.settings.github_sync_max_file_bytes,
                                ),
                            )
                        except GitHubBlobTooLargeError:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=est_bytes,
                                sanitized_size_bytes=None,
                                is_binary=False,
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
                                is_binary=False,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="skipped",
                                redaction_status="not_applicable",
                                skip_reason="blob_unavailable",
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                            )

                        actual_raw_len = len(blob.content_bytes)
                        if not await reservation.adjust_actual(actual_raw_len):
                            budget_hit = True
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=False,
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

                        decoded = strict_decode_text_bytes(blob.content_bytes)
                        if not decoded.ok or decoded.text is None:
                            return StagedFileRecord(
                                path=path,
                                git_mode=entry.mode,
                                blob_sha=entry.sha,
                                size_bytes=actual_raw_len,
                                sanitized_size_bytes=None,
                                is_binary=decoded.is_binary,
                                is_symlink=False,
                                is_submodule=False,
                                encoding=None,
                                retrieval_status="skipped",
                                redaction_status="not_applicable",
                                skip_reason=decoded.skip_reason,
                                sanitized_storage_key=None,
                                sanitized_sha256=None,
                                redactions_count=0,
                                redaction_findings=[],
                            )

                        # Fail closed if isolated secret scanner fails, times out, or leaks verification
                        try:
                            scan_outcome = await asyncio.to_thread(
                                self._get_scanner().scan_and_verify,
                                decoded.text,
                            )
                        except GitHubSecretRedactionError:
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
                            stored_key = await asyncio.to_thread(
                                self.storage.save_bytes_atomic,
                                target_key,
                                sanitized_bytes,
                            )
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

            total_blobs_to_process = len(to_process) + reused_staged_count + len(carried_over_records)
            processed_so_far = reused_staged_count + len(carried_over_records)
            _checkpoint("retrieving_and_redacting", processed_so_far, total_blobs_to_process)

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
                processed_so_far += len(batch)
                _checkpoint("retrieving_and_redacting", processed_so_far, total_blobs_to_process)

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
                files_skipped = sum(1 for f in staged_all if f.retrieval_status == "skipped")
                files_failed = sum(1 for f in staged_all if f.retrieval_status == "failed")
                files_quarantined = sum(1 for f in staged_all if f.redaction_status == "quarantined")
                secrets_redacted_total = sum(f.redactions_count for f in staged_all)
                sanitized_bytes_persisted = sum(
                    int(f.sanitized_size_bytes or 0)
                    for f in staged_all
                    if f.retrieval_status == "retrieved"
                )

            all_partial_reasons = list(partial_reasons)
            if budget_hit:
                all_partial_reasons.append("RETRIEVAL_BUDGET_REACHED")
            if files_quarantined > 0 or files_failed > 0:
                all_partial_reasons.append("FILES_QUARANTINED_OR_FAILED")
            is_partial = bool(tree_partial or all_partial_reasons)

            summary.update(
                {
                    "stage": "source_retrieval",
                    "source_retrieved": True,
                    "is_partial": is_partial,
                    "files_retrieved": files_retrieved,
                    "files_skipped": files_skipped,
                    "files_failed": files_failed,
                    "files_quarantined": files_quarantined,
                    "secrets_redacted_total": secrets_redacted_total,
                    "sanitized_bytes_persisted": sanitized_bytes_persisted,
                }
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
            if job_scope == "full_pipeline":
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
            checkpoint("walking_tree_bfs", requests_used, max_requests)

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
