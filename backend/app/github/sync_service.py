"""Stage 2A repository synchronization service (metadata, branch HEAD & Git tree discovery)."""

from __future__ import annotations

import logging
import posixpath
import uuid
from collections import Counter, deque
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.github.client import GitHubRemoteRepoRecord, GitHubTreeEntry, redact_github_secrets
from app.github.exceptions import (
    GitHubEmptyRepositoryError,
    GitHubNotConnectedError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubReconnectRequiredError,
    GitHubResourceNotFoundError,
    GitHubUpstreamError,
)
from app.github.job_manager import (
    GitHubSyncJobManager,
    TreeDiscoveryResult,
    _CancelledSyncError,
)
from app.github.service import GitHubIntegrationService
from app.models.github import GitHubRepository, GitHubSyncJob

logger = logging.getLogger("raiha.github.sync")

DEFAULT_EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "out",
        ".next",
        ".nuxt",
        "coverage",
        ".nyc_output",
        "target",
        "vendor",
        ".gradle",
    }
)


def _has_excluded_segment(path: str) -> bool:
    parts = path.split("/")
    return any(part in DEFAULT_EXCLUDED_DIR_NAMES for part in parts[:-1])


def _is_excluded_directory_path(path: str) -> bool:
    return any(part in DEFAULT_EXCLUDED_DIR_NAMES for part in path.split("/"))


class GitHubRepositorySyncService:
    """Executes Stage 2A GitHub tree discovery without holding DB transactions during HTTP I/O."""

    def __init__(
        self,
        *,
        github_service: GitHubIntegrationService | None = None,
        job_manager: GitHubSyncJobManager | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.github_service = github_service or GitHubIntegrationService(
            settings=self.settings
        )
        self.job_manager = job_manager or GitHubSyncJobManager()

    @staticmethod
    def _build_stage2a_summary(
        *,
        entries: list[GitHubTreeEntry],
        excluded_entries_count: int,
        tree_truncated: bool,
        truncation_strategy: str,
        is_partial: bool,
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

        top_extensions = dict(extension_counts.most_common(25))
        summary: dict[str, Any] = {
            "stage": "tree_discovery",
            "files_indexed": False,
            "tech_stack_detected": False,
            "source_retrieved": False,
            "is_partial": is_partial,
            "tree_truncated": tree_truncated,
            "truncation_strategy": truncation_strategy,
            "blobs_discovered": blobs_discovered,
            "directories_discovered": directories_discovered,
            "symlinks_detected": symlinks_detected,
            "submodules_detected": submodules_detected,
            "excluded_entries": excluded_entries_count,
            "top_level_directories": sorted(top_level_dirs)[:25],
            "extension_counts": top_extensions,
        }
        return (
            blobs_discovered,
            directories_discovered,
            symlinks_detected,
            submodules_detected,
            summary,
        )

    async def execute_claimed_job(
        self,
        *,
        session_factory: sessionmaker[Session],
        job_id: uuid.UUID,
        worker_id: str,
    ) -> GitHubSyncJob | None:
        """Run a claimed sync job cleanly across short DB transactions and GitHub API calls."""
        with session_factory() as db:
            job = db.get(GitHubSyncJob, job_id)
            if job is None or job.status != "processing" or job.worker_id != worker_id:
                return job
            repo = db.get(GitHubRepository, job.repository_id)
            if repo is None:
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )
            if job.cancel_requested:
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )
            owner_id = job.owner_id
            full_name = repo.full_name
            sync_mode = job.sync_mode
            previous_branch = repo.default_branch

        client = self.github_service.client

        try:
            # Phase 1: Refresh repository metadata + resolve default branch HEAD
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
            except GitHubEmptyRepositoryError:
                _, _, _, _, summary = self._build_stage2a_summary(
                    entries=[],
                    excluded_entries_count=0,
                    tree_truncated=False,
                    truncation_strategy="empty_repo",
                    is_partial=False,
                )
                discovery = TreeDiscoveryResult(
                    branch=target_branch,
                    commit_sha=None,
                    tree_sha=None,
                    sync_mode=sync_mode,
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
                    return self.job_manager.finalize_sync_success(
                        db,
                        job_id=job_id,
                        worker_id=worker_id,
                        remote_repo=remote_repo,
                        discovery=discovery,
                    )

            _checkpoint("walking_tree", 0, 1)
            recursive_tree = await self.github_service.run_with_token_session_factory(
                session_factory,
                owner_id,
                lambda token: client.get_git_tree(
                    access_token=token,
                    full_name=remote_repo.full_name,
                    tree_sha=branch_head.tree_sha,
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

                is_partial = False
                tree_truncated = False
                strategy = "recursive"
                partial_reasons: list[str] = []
            else:
                # Bounded BFS fallback when recursive tree is truncated or exceeds max entries
                kept_entries, excluded_count, bfs_partial = await self._bfs_walk_tree(
                    session_factory=session_factory,
                    owner_id=owner_id,
                    full_name=remote_repo.full_name,
                    root_tree_sha=branch_head.tree_sha,
                    max_entries=max_entries,
                    max_requests=max_requests,
                    checkpoint=_checkpoint,
                )
                is_partial = bool(bfs_partial)
                tree_truncated = bool(recursive_tree.truncated or bfs_partial)
                strategy = "bfs_fallback"
                partial_reasons = ["GIT_TREE_TRUNCATED"] if is_partial else []

            (
                blobs_discovered,
                directories_discovered,
                symlinks_detected,
                submodules_detected,
                summary,
            ) = self._build_stage2a_summary(
                entries=kept_entries,
                excluded_entries_count=excluded_count,
                tree_truncated=tree_truncated,
                truncation_strategy=strategy,
                is_partial=is_partial,
            )

            discovery = TreeDiscoveryResult(
                branch=branch_head.branch,
                commit_sha=branch_head.commit_sha,
                tree_sha=branch_head.tree_sha,
                sync_mode=sync_mode,
                is_partial=is_partial,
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
                )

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
