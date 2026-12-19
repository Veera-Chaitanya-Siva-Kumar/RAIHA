"""Stage 3C Dependency Analysis Service, snapshot-pinned staging/activation, and Read APIs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import and_, case, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.github.dependencies.base import (
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    SCOPE_DEV,
    SCOPE_RUNTIME,
    VerifiedArtifactInput,
)
from app.github.dependencies.registry import (
    is_dependency_artifact,
    parse_repository_dependencies,
)
from app.github.exceptions import (
    GitHubDependencyAnalysisRequiresSourcesError,
    GitHubInvalidPathError,
    GitHubPermissionError,
    GitHubResourceNotFoundError,
    GitHubSnapshotChangedError,
)
from app.github.job_manager import GitHubSyncJobManager, _CancelledSyncError
from app.github.read_service import escape_like_pattern
from app.github.schemas import (
    GitHubDependencyEdgeItem,
    GitHubDependencyRelatedItem,
    GitHubDependencySummaryResponse,
    GitHubRepositoryDependencyDetailResponse,
    GitHubRepositoryDependencyGraphResponse,
    GitHubRepositoryDependencyItemResponse,
    GitHubRepositoryDependencyListResponse,
)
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

logger = logging.getLogger("raiha.github.dependencies")

MAX_SEARCH_LENGTH = 256
DependencySortBy = Literal[
    "package_name",
    "ecosystem",
    "resolved_version",
    "dependency_depth",
    "dependency_scope",
]
SortOrderOption = Literal["asc", "desc"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _validate_filter_token(
    raw_value: str | None,
    *,
    field_name: str,
    max_length: int,
) -> str | None:
    if raw_value is None:
        return None
    if "\x00" in raw_value or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in raw_value
    ):
        raise GitHubInvalidPathError(
            f"{field_name} contains unsupported control characters (GITHUB_INVALID_PATH)."
        )
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise GitHubInvalidPathError(
            f"{field_name} exceeds maximum length of {max_length} characters (GITHUB_INVALID_PATH)."
        )
    return cleaned


def _to_verified_artifact(row: GitHubRepositoryFile) -> VerifiedArtifactInput:
    return VerifiedArtifactInput(
        path=row.path,
        file_id=row.id,
        retrieval_status=row.retrieval_status,
        redaction_status=row.redaction_status,
        sanitized_storage_key=row.sanitized_storage_key,
        sanitized_sha256=row.sanitized_sha256,
        sanitized_size_bytes=row.sanitized_size_bytes,
    )


def _build_dep_ctx_cte(repo_id: uuid.UUID, owner_id: uuid.UUID):
    """Single-CTE anchor binding repository, active sync, and active dependency run."""
    r = GitHubRepository.__table__
    s = GitHubRepositorySync.__table__
    dr = GitHubRepositoryDependencyRun.__table__

    return (
        select(
            r.c.id.label("repo_id"),
            r.c.owner_id.label("owner_id"),
            r.c.active_sync_id.label("active_sync_id"),
            s.c.id.label("sync_id"),
            s.c.commit_sha.label("commit_sha"),
            s.c.branch.label("branch"),
            s.c.sync_scope.label("sync_scope"),
            dr.c.id.label("dependency_run_id"),
            dr.c.analyzer_version.label("analyzer_version"),
            dr.c.status.label("dep_run_status"),
            dr.c.has_lockfile_coverage.label("has_lockfile_coverage"),
            dr.c.manifests_discovered_count.label("manifests_discovered_count"),
            dr.c.manifests_parsed_count.label("manifests_parsed_count"),
            dr.c.lockfiles_parsed_count.label("lockfiles_parsed_count"),
            dr.c.total_dependencies_count.label("total_dependencies_count"),
            dr.c.direct_dependencies_count.label("direct_dependencies_count"),
            dr.c.transitive_dependencies_count.label("transitive_dependencies_count"),
            dr.c.unknown_depth_dependencies_count.label("unknown_depth_dependencies_count"),
            dr.c.runtime_dependencies_count.label("runtime_dependencies_count"),
            dr.c.dev_dependencies_count.label("dev_dependencies_count"),
            dr.c.resolved_dependencies_count.label("resolved_dependencies_count"),
            dr.c.unresolved_dependencies_count.label("unresolved_dependencies_count"),
            dr.c.edges_count.label("edges_count"),
            dr.c.ecosystems_detected.label("ecosystems_detected"),
            dr.c.partial_reasons.label("partial_reasons"),
            dr.c.completed_at.label("analyzed_at"),
        )
        .select_from(
            r.outerjoin(
                s,
                and_(
                    s.c.id == r.c.active_sync_id,
                    s.c.repository_id == r.c.id,
                    s.c.owner_id == r.c.owner_id,
                ),
            ).outerjoin(
                dr,
                and_(
                    dr.c.sync_id == s.c.id,
                    dr.c.repository_id == r.c.id,
                    dr.c.owner_id == r.c.owner_id,
                    dr.c.is_active.is_(True),
                ),
            )
        )
        .where(r.c.id == repo_id, r.c.owner_id == owner_id)
        .cte("dep_ctx")
    )


def _resolve_owned_dep_ctx(
    db: Session,
    *,
    owner_id: uuid.UUID,
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None,
):
    ctx_cte = _build_dep_ctx_cte(repo_id, owner_id)
    ctx_row = db.execute(select(ctx_cte)).mappings().first()
    if ctx_row is None:
        exists_repo = db.get(GitHubRepository, repo_id)
        if exists_repo is None:
            raise GitHubResourceNotFoundError("Registered repository was not found.")
        raise GitHubPermissionError("You do not have permission to access this repository.")

    if sync_id is not None and ctx_row["active_sync_id"] != sync_id:
        raise GitHubSnapshotChangedError(active_sync_id=ctx_row["active_sync_id"])

    has_source_snapshot = (
        ctx_row["sync_id"] is not None
        and ctx_row["sync_scope"] != "tree_discovery"
    )
    analyzed = has_source_snapshot and ctx_row["dependency_run_id"] is not None
    return ctx_row, has_source_snapshot, analyzed


def _row_to_dep_item(row: Any) -> GitHubRepositoryDependencyItemResponse:
    return GitHubRepositoryDependencyItemResponse(
        id=row["id"],
        ecosystem=row["ecosystem"],
        package_name=row["package_name"],
        normalized_name=row["normalized_name"],
        declared_requirement=row["declared_requirement"],
        resolved_version=row["resolved_version"],
        version_source=row["version_source"],
        dependency_depth=row["dependency_depth"],
        dependency_scope=row["dependency_scope"],
        relationship_source=row["relationship_source"],
        manifest_file_id=row["manifest_file_id"],
        lockfile_file_id=row["lockfile_file_id"],
        manifest_path=row["manifest_path"],
        lockfile_path=row["lockfile_path"],
        extra_metadata=dict(row["extra_metadata"] or {}),
    )


class RepositoryDependencyService:
    """Executes Stage 3C snapshot-pinned dependency analysis and serves Read APIs."""

    def __init__(
        self,
        *,
        job_manager: GitHubSyncJobManager | None = None,
        storage: LocalStorageBackend | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.job_manager = job_manager or GitHubSyncJobManager()
        self.storage = storage or LocalStorageBackend(self.settings.resolved_storage_path)

    def execute_dependency_analysis_job(
        self,
        *,
        session_factory: sessionmaker[Session],
        job_id: uuid.UUID,
        worker_id: str,
        pinned_sync_id: uuid.UUID | None = None,
        preserve_active_source_on_failure: bool = True,
    ) -> GitHubSyncJob | None:
        """Analyze active sanitized snapshot manifests & lockfiles with zero GitHub/external calls."""
        staging_run_id: uuid.UUID | None = None
        target_sync_id: uuid.UUID | None = pinned_sync_id
        analyzer_version = self.settings.github_dep_analyzer_version

        def _checkpoint(phase: str, completed: int, total: int) -> None:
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

        try:
            # Tx 1: Lock job -> repo, pin snapshot, prepare staging run, load dependency artifact rows
            with session_factory() as db:
                job = db.scalar(
                    select(GitHubSyncJob)
                    .where(GitHubSyncJob.id == job_id)
                    .with_for_update()
                )
                if job is None or job.status != "processing" or job.worker_id != worker_id:
                    return job

                repo = db.scalar(
                    select(GitHubRepository)
                    .where(GitHubRepository.id == job.repository_id)
                    .with_for_update()
                )
                if repo is None or job.cancel_requested:
                    return self.job_manager.record_cancelled(
                        db, job_id=job_id, worker_id=worker_id
                    )

                repo_id = repo.id
                owner_id = repo.owner_id
                target_sync_id = pinned_sync_id or repo.active_sync_id
                if target_sync_id is None:
                    raise GitHubDependencyAnalysisRequiresSourcesError()

                sync_row = db.get(GitHubRepositorySync, target_sync_id)
                if (
                    sync_row is None
                    or sync_row.repository_id != repo_id
                    or sync_row.owner_id != owner_id
                    or sync_row.sync_scope == "tree_discovery"
                ):
                    raise GitHubDependencyAnalysisRequiresSourcesError()

                commit_sha = sync_row.commit_sha or "empty"
                now = _utcnow()

                existing_staging = db.scalar(
                    select(GitHubRepositoryDependencyRun)
                    .where(
                        GitHubRepositoryDependencyRun.sync_id == target_sync_id,
                        GitHubRepositoryDependencyRun.status == "staging",
                    )
                    .with_for_update()
                )

                if (
                    existing_staging is not None
                    and job.attempt_count > 1
                    and existing_staging.commit_sha == commit_sha
                    and existing_staging.analyzer_version == analyzer_version
                ):
                    # Retry idempotency: purge partial child records on resumed staging run cleanly
                    db.execute(
                        delete(GitHubRepositoryDependencyEdge).where(
                            GitHubRepositoryDependencyEdge.dependency_run_id
                            == existing_staging.id
                        )
                    )
                    db.execute(
                        delete(GitHubRepositoryDependency).where(
                            GitHubRepositoryDependency.dependency_run_id
                            == existing_staging.id
                        )
                    )
                    staging_run = existing_staging
                else:
                    if existing_staging is not None:
                        existing_staging.status = "failed"
                        existing_staging.is_active = False
                        existing_staging.error_code = "STALE_STAGING_RECLAIMED"
                        existing_staging.completed_at = now
                        db.flush()

                    staging_run = GitHubRepositoryDependencyRun(
                        sync_id=target_sync_id,
                        repository_id=repo_id,
                        owner_id=owner_id,
                        commit_sha=commit_sha,
                        analyzer_version=analyzer_version,
                        status="staging",
                        is_active=False,
                        started_at=now,
                    )
                    db.add(staging_run)
                    db.flush()

                staging_run_id = staging_run.id

                file_rows = list(
                    db.scalars(
                        select(GitHubRepositoryFile)
                        .where(
                            GitHubRepositoryFile.sync_id == target_sync_id,
                            GitHubRepositoryFile.repository_id == repo_id,
                            GitHubRepositoryFile.owner_id == owner_id,
                        )
                        .order_by(
                            GitHubRepositoryFile.path.asc(),
                            GitHubRepositoryFile.id.asc(),
                        )
                    ).all()
                )
                artifacts = [
                    _to_verified_artifact(row)
                    for row in file_rows
                    if is_dependency_artifact(row.path) and not row.is_binary
                ]
                allowed_file_ids = {row.id for row in file_rows}

                job.progress_phase = "parsing_dependencies"
                job.progress_total = len(artifacts)
                job.progress_completed = 0
                db.commit()

            # Outside DB locks: verify SHA-256 & parse sanitized manifests/lockfiles cleanly
            _checkpoint("parsing_dependencies", 0, len(artifacts))
            parse_result = parse_repository_dependencies(
                artifacts,
                storage=self.storage,
                max_manifest_bytes=self.settings.github_sync_max_file_bytes,
                max_lockfile_bytes=self.settings.github_sync_max_lockfile_bytes,
                max_total_deps=self.settings.github_dep_max_total_dependencies,
                max_total_edges=self.settings.github_dep_max_total_edges,
                analyzer_version=analyzer_version,
            )

            total_deps = len(parse_result.dependencies)
            _checkpoint("persisting_dependencies", 0, total_deps)

            # Pre-assign UUIDs deterministically before batched inserts so edges map cleanly
            dep_id_by_key: dict[str, uuid.UUID] = {}
            dep_rows_payload: list[dict[str, Any]] = []
            for dep in parse_result.dependencies:
                if dep.manifest_file_id is not None and dep.manifest_file_id not in allowed_file_ids:
                    raise RuntimeError("Manifest file reference escaped snapshot ownership boundary.")
                if dep.lockfile_file_id is not None and dep.lockfile_file_id not in allowed_file_ids:
                    raise RuntimeError("Lockfile reference escaped snapshot ownership boundary.")

                dep_uuid = uuid.uuid4()
                dep_id_by_key[dep.dependency_key] = dep_uuid
                dep_rows_payload.append(
                    {
                        "id": dep_uuid,
                        "dependency_run_id": staging_run_id,
                        "sync_id": target_sync_id,
                        "repository_id": repo_id,
                        "owner_id": owner_id,
                        "manifest_file_id": dep.manifest_file_id,
                        "lockfile_file_id": dep.lockfile_file_id,
                        "ecosystem": dep.ecosystem[:32],
                        "package_name": dep.package_name[:255],
                        "normalized_name": dep.normalized_name[:255],
                        "declared_requirement": dep.declared_requirement[:255]
                        if dep.declared_requirement is not None
                        else None,
                        "resolved_version": dep.resolved_version[:128]
                        if dep.resolved_version is not None
                        else None,
                        "version_source": dep.version_source[:32],
                        "dependency_depth": dep.dependency_depth[:16],
                        "dependency_scope": dep.dependency_scope[:16],
                        "relationship_source": dep.relationship_source[:32],
                        "manifest_path": dep.manifest_path[:1024]
                        if dep.manifest_path is not None
                        else None,
                        "lockfile_path": dep.lockfile_path[:1024]
                        if dep.lockfile_path is not None
                        else None,
                        "dependency_key": dep.dependency_key[:512],
                        "extra_metadata": dict(dep.extra_metadata or {}),
                    }
                )

            batch_size = self.settings.github_dep_batch_size
            persisted_count = 0
            for start in range(0, len(dep_rows_payload), batch_size):
                batch = dep_rows_payload[start : start + batch_size]
                with session_factory() as db:
                    run_row = db.get(GitHubRepositoryDependencyRun, staging_run_id)
                    if run_row is None or run_row.status != "staging":
                        raise RuntimeError("Staging dependency run is no longer active.")
                    if batch:
                        stmt = pg_insert(GitHubRepositoryDependency).values(batch)
                        db.execute(
                            stmt.on_conflict_do_nothing(constraint="uq_gh_deps_run_key")
                        )
                        db.commit()
                persisted_count += len(batch)
                _checkpoint("persisting_dependencies", persisted_count, total_deps)

            edge_rows_payload: list[dict[str, Any]] = []
            for edge in parse_result.edges:
                p_id = dep_id_by_key.get(edge.parent_key)
                c_id = dep_id_by_key.get(edge.child_key)
                if p_id is None or c_id is None or p_id == c_id:
                    continue
                edge_rows_payload.append(
                    {
                        "id": uuid.uuid4(),
                        "dependency_run_id": staging_run_id,
                        "sync_id": target_sync_id,
                        "repository_id": repo_id,
                        "owner_id": owner_id,
                        "parent_dependency_id": p_id,
                        "child_dependency_id": c_id,
                        "relationship_type": edge.relationship_type[:24],
                    }
                )

            for start in range(0, len(edge_rows_payload), batch_size):
                edge_batch = edge_rows_payload[start : start + batch_size]
                with session_factory() as db:
                    run_row = db.get(GitHubRepositoryDependencyRun, staging_run_id)
                    if run_row is None or run_row.status != "staging":
                        raise RuntimeError("Staging dependency run is no longer active.")
                    if edge_batch:
                        stmt = pg_insert(GitHubRepositoryDependencyEdge).values(edge_batch)
                        db.execute(
                            stmt.on_conflict_do_nothing(
                                constraint="uq_gh_dep_edges_run_parent_child_type"
                            )
                        )
                        db.commit()
                _checkpoint("persisting_dependencies", total_deps, total_deps)

            # Compute exact summary metrics from parsed records & edges
            direct_count = sum(
                1 for d in parse_result.dependencies if d.dependency_depth == DEPTH_DIRECT
            )
            transitive_count = sum(
                1 for d in parse_result.dependencies if d.dependency_depth == DEPTH_TRANSITIVE
            )
            unknown_depth_count = sum(
                1 for d in parse_result.dependencies if d.dependency_depth == DEPTH_UNKNOWN
            )
            runtime_count = sum(
                1 for d in parse_result.dependencies if d.dependency_scope == SCOPE_RUNTIME
            )
            dev_count = sum(
                1 for d in parse_result.dependencies if d.dependency_scope == SCOPE_DEV
            )
            resolved_count = sum(
                1 for d in parse_result.dependencies if d.resolved_version is not None
            )
            unresolved_count = total_deps - resolved_count

            metrics = {
                "manifests_discovered_count": parse_result.manifests_discovered,
                "manifests_parsed_count": parse_result.manifests_parsed,
                "lockfiles_parsed_count": parse_result.lockfiles_parsed,
                "total_dependencies_count": total_deps,
                "direct_dependencies_count": direct_count,
                "transitive_dependencies_count": transitive_count,
                "unknown_depth_dependencies_count": unknown_depth_count,
                "runtime_dependencies_count": runtime_count,
                "dev_dependencies_count": dev_count,
                "resolved_dependencies_count": resolved_count,
                "unresolved_dependencies_count": unresolved_count,
                "edges_count": len(edge_rows_payload),
                "has_lockfile_coverage": parse_result.has_lockfile_coverage,
                "ecosystems_detected": list(parse_result.ecosystems_detected),
                "partial_reasons": list(parse_result.partial_reasons),
            }

            with session_factory() as db:
                return self._finalize_activation(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    target_sync_id=target_sync_id,
                    staging_run_id=staging_run_id,
                    metrics=metrics,
                )

        except _CancelledSyncError:
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="cancelled",
                    error_code="CANCELLED_BY_USER",
                    error_message="Dependency analysis was cancelled by user.",
                )
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )

        except GitHubDependencyAnalysisRequiresSourcesError as exc:
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="failed",
                    error_code=exc.code,
                    error_message=exc.message,
                )
                return self._record_failure_preserving_snapshot(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    preserve_snapshot=preserve_active_source_on_failure,
                )

        except Exception as exc:
            logger.warning(
                "GitHub dependency analysis job %s failed unexpectedly: %s",
                job_id,
                type(exc).__name__,
            )
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="failed",
                    error_code="GITHUB_DEPENDENCY_ANALYSIS_FAILED",
                    error_message="Unexpected internal failure during repository dependency analysis.",
                )
                return self._record_failure_preserving_snapshot(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code="GITHUB_DEPENDENCY_ANALYSIS_FAILED",
                    error_message="Repository dependency analysis failed; active snapshot preserved.",
                    preserve_snapshot=preserve_active_source_on_failure,
                )

    def _finalize_activation(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        target_sync_id: uuid.UUID,
        staging_run_id: uuid.UUID,
        metrics: dict[str, Any],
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
            job.heartbeat_at = None
            job.error_code = "REPOSITORY_DELETED"
            job.error_message = "Registered repository no longer exists."
            db.commit()
            return job

        sync_row = db.scalar(
            select(GitHubRepositorySync)
            .where(GitHubRepositorySync.id == target_sync_id)
            .with_for_update()
        )
        runs = list(
            db.scalars(
                select(GitHubRepositoryDependencyRun)
                .where(GitHubRepositoryDependencyRun.sync_id == target_sync_id)
                .order_by(GitHubRepositoryDependencyRun.id.asc())
                .with_for_update()
            ).all()
        )
        staging_run = next((r for r in runs if r.id == staging_run_id), None)
        existing_active = next(
            (r for r in runs if r.is_active and r.id != staging_run_id), None
        )

        if staging_run is None or sync_row is None:
            raise RuntimeError("Staging dependency run disappeared prior to activation.")

        if job.cancel_requested:
            staging_run.status = "cancelled"
            staging_run.is_active = False
            staging_run.error_code = "CANCELLED_BY_USER"
            staging_run.error_message = "Dependency analysis was cancelled by user."
            staging_run.completed_at = now

            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Dependency analysis was cancelled by user."
            repo.sync_status = self.job_manager._restored_idle_repo_status(repo)
            db.commit()
            db.refresh(job)
            return job

        staging_run.manifests_discovered_count = metrics["manifests_discovered_count"]
        staging_run.manifests_parsed_count = metrics["manifests_parsed_count"]
        staging_run.lockfiles_parsed_count = metrics["lockfiles_parsed_count"]
        staging_run.total_dependencies_count = metrics["total_dependencies_count"]
        staging_run.direct_dependencies_count = metrics["direct_dependencies_count"]
        staging_run.transitive_dependencies_count = metrics["transitive_dependencies_count"]
        staging_run.unknown_depth_dependencies_count = metrics["unknown_depth_dependencies_count"]
        staging_run.runtime_dependencies_count = metrics["runtime_dependencies_count"]
        staging_run.dev_dependencies_count = metrics["dev_dependencies_count"]
        staging_run.resolved_dependencies_count = metrics["resolved_dependencies_count"]
        staging_run.unresolved_dependencies_count = metrics["unresolved_dependencies_count"]
        staging_run.edges_count = metrics["edges_count"]
        staging_run.has_lockfile_coverage = metrics["has_lockfile_coverage"]
        staging_run.ecosystems_detected = metrics["ecosystems_detected"]
        staging_run.partial_reasons = metrics["partial_reasons"]
        staging_run.completed_at = now

        # Stale snapshot guard: never activate if active_sync_id moved to another commit/sync
        if repo.active_sync_id != target_sync_id:
            staging_run.status = "superseded"
            staging_run.is_active = False
            staging_run.error_code = "STALE_SNAPSHOT_SUPERSEDED"
            staging_run.error_message = (
                "Active repository snapshot changed before dependency analysis completed."
            )
            job.status = "completed"
            job.progress_phase = "completed"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "STALE_SNAPSHOT_SUPERSEDED"
            job.error_message = (
                "Dependency analysis finished for an older snapshot and was not activated."
            )
            db.commit()
            db.refresh(job)
            return job

        is_partial_run = len(metrics["partial_reasons"]) > 0
        run_status = "partially_completed" if is_partial_run else "completed"

        if (
            existing_active is not None
            and existing_active.status == "completed"
            and is_partial_run
        ):
            staging_run.status = "partially_completed"
            staging_run.is_active = False
            staging_run.error_code = "PARTIAL_CANNOT_REPLACE_COMPLETED"
            staging_run.error_message = (
                "Partial dependency re-analysis did not replace existing completed run."
            )
            repo.sync_status = self.job_manager._restored_idle_repo_status(repo)
            job.status = "completed"
            job.progress_phase = "completed"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "PARTIAL_CANNOT_REPLACE_COMPLETED"
            job.error_message = staging_run.error_message
            db.commit()
            db.refresh(job)
            return job

        if existing_active is not None:
            existing_active.is_active = False
            existing_active.status = "superseded"
            db.flush()

        staging_run.status = run_status
        staging_run.is_active = True
        staging_run.error_code = None
        staging_run.error_message = None

        updated_sync_summary = dict(sync_row.sync_summary or {})
        updated_sync_summary["dependencies_analyzed"] = True
        updated_sync_summary["dependency_analyzer_version"] = staging_run.analyzer_version
        updated_sync_summary["total_dependencies_count"] = staging_run.total_dependencies_count
        sync_row.sync_summary = updated_sync_summary

        repo_summary = dict(repo.sync_summary or {})
        repo_summary["dependencies_analyzed"] = True
        repo_summary["dependency_analyzer_version"] = staging_run.analyzer_version
        repo_summary["total_dependencies_count"] = staging_run.total_dependencies_count
        repo.sync_summary = repo_summary
        repo.last_sync_error_code = None
        repo.sync_status = self.job_manager._restored_idle_repo_status(repo)

        job.status = "completed"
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

    @staticmethod
    def _mark_staging_run_terminal(
        db: Session,
        *,
        staging_run_id: uuid.UUID | None,
        status: str,
        error_code: str,
        error_message: str,
    ) -> None:
        if staging_run_id is None:
            return
        run_row = db.scalar(
            select(GitHubRepositoryDependencyRun)
            .where(GitHubRepositoryDependencyRun.id == staging_run_id)
            .with_for_update()
        )
        if run_row is not None and run_row.status == "staging":
            run_row.status = status
            run_row.is_active = False
            run_row.error_code = error_code[:64]
            run_row.error_message = error_message[:500]
            run_row.completed_at = _utcnow()
            db.flush()

    def _record_failure_preserving_snapshot(
        self,
        db: Session,
        *,
        job_id: uuid.UUID,
        worker_id: str,
        error_code: str,
        error_message: str,
        preserve_snapshot: bool,
    ) -> GitHubSyncJob | None:
        if not preserve_snapshot:
            return self.job_manager.record_terminal_failure(
                db,
                job_id=job_id,
                worker_id=worker_id,
                error_code=error_code,
                error_message=error_message,
                target_repo_status="failed",
            )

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
        job.status = "failed"
        job.completed_at = now
        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = error_code[:64]
        job.error_message = error_message[:500]

        if repo is not None:
            repo.sync_status = self.job_manager._restored_idle_repo_status(repo)
            repo.last_sync_error_code = error_code[:64]

        db.commit()
        db.refresh(job)
        return job

    # --------------------------------------------------------------------- #
    # Snapshot-Pinned Read APIs (zero GitHub API calls, zero storage keys)
    # --------------------------------------------------------------------- #

    @staticmethod
    def get_summary(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
    ) -> GitHubDependencySummaryResponse:
        ctx, has_source_snapshot, analyzed = _resolve_owned_dep_ctx(
            db, owner_id=owner_id, repo_id=repo_id, sync_id=sync_id
        )
        if not has_source_snapshot or not analyzed:
            return GitHubDependencySummaryResponse(
                analyzed=False,
                has_source_snapshot=has_source_snapshot,
                repository_id=repo_id,
                sync_id=ctx["sync_id"] if has_source_snapshot else None,
                commit_sha=ctx["commit_sha"] if has_source_snapshot else None,
                branch=ctx["branch"] if has_source_snapshot else None,
                status="not_analyzed",
            )

        dep_run_id = ctx["dependency_run_id"]
        d = GitHubRepositoryDependency.__table__
        eco_rows = db.execute(
            select(d.c.ecosystem, func.count(d.c.id).label("cnt"))
            .where(
                d.c.dependency_run_id == dep_run_id,
                d.c.sync_id == ctx["sync_id"],
                d.c.repository_id == repo_id,
                d.c.owner_id == owner_id,
            )
            .group_by(d.c.ecosystem)
            .order_by(d.c.ecosystem.asc())
        ).all()
        ecosystem_breakdown = {str(r[0]): int(r[1]) for r in eco_rows}

        return GitHubDependencySummaryResponse(
            analyzed=True,
            has_source_snapshot=True,
            repository_id=repo_id,
            sync_id=ctx["sync_id"],
            commit_sha=ctx["commit_sha"],
            branch=ctx["branch"],
            dependency_run_id=dep_run_id,
            analyzer_version=ctx["analyzer_version"],
            status=str(ctx["dep_run_status"] or "completed"),
            has_lockfile_coverage=bool(ctx["has_lockfile_coverage"]),
            manifests_discovered_count=int(ctx["manifests_discovered_count"] or 0),
            manifests_parsed_count=int(ctx["manifests_parsed_count"] or 0),
            lockfiles_parsed_count=int(ctx["lockfiles_parsed_count"] or 0),
            total_dependencies_count=int(ctx["total_dependencies_count"] or 0),
            direct_dependencies_count=int(ctx["direct_dependencies_count"] or 0),
            transitive_dependencies_count=int(ctx["transitive_dependencies_count"] or 0),
            unknown_depth_dependencies_count=int(ctx["unknown_depth_dependencies_count"] or 0),
            runtime_dependencies_count=int(ctx["runtime_dependencies_count"] or 0),
            dev_dependencies_count=int(ctx["dev_dependencies_count"] or 0),
            resolved_dependencies_count=int(ctx["resolved_dependencies_count"] or 0),
            unresolved_dependencies_count=int(ctx["unresolved_dependencies_count"] or 0),
            edges_count=int(ctx["edges_count"] or 0),
            ecosystems_detected=list(ctx["ecosystems_detected"] or []),
            ecosystem_breakdown=ecosystem_breakdown,
            partial_reasons=list(ctx["partial_reasons"] or []),
            analyzed_at=ctx["analyzed_at"],
        )

    @staticmethod
    def list_dependencies(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
        ecosystem: str | None = None,
        depth: str | None = None,
        scope: str | None = None,
        version_source: str | None = None,
        search: str | None = None,
        sort_by: DependencySortBy = "package_name",
        sort_order: SortOrderOption = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> GitHubRepositoryDependencyListResponse:
        validated_eco = _validate_filter_token(ecosystem, field_name="ecosystem", max_length=32)
        validated_depth = _validate_filter_token(depth, field_name="depth", max_length=16)
        validated_scope = _validate_filter_token(scope, field_name="scope", max_length=16)
        validated_ver_src = _validate_filter_token(
            version_source, field_name="version_source", max_length=32
        )
        validated_search = _validate_filter_token(
            search, field_name="search", max_length=MAX_SEARCH_LENGTH
        )

        ctx, has_source_snapshot, analyzed = _resolve_owned_dep_ctx(
            db, owner_id=owner_id, repo_id=repo_id, sync_id=sync_id
        )
        if not has_source_snapshot or not analyzed:
            return GitHubRepositoryDependencyListResponse(
                repository_id=repo_id,
                has_source_snapshot=has_source_snapshot,
                analyzed=False,
                sync_id=ctx["sync_id"] if has_source_snapshot else None,
                commit_sha=ctx["commit_sha"] if has_source_snapshot else None,
                branch=ctx["branch"] if has_source_snapshot else None,
                dependency_run_id=None,
                analyzer_version=None,
                total=0,
                limit=limit,
                offset=offset,
                items=[],
            )

        d = GitHubRepositoryDependency.__table__
        clauses: list[Any] = [
            d.c.dependency_run_id == ctx["dependency_run_id"],
            d.c.sync_id == ctx["sync_id"],
            d.c.repository_id == repo_id,
            d.c.owner_id == owner_id,
        ]
        if validated_eco is not None:
            clauses.append(func.lower(d.c.ecosystem) == validated_eco.lower())
        if validated_depth is not None:
            clauses.append(d.c.dependency_depth == validated_depth.lower())
        if validated_scope is not None:
            clauses.append(d.c.dependency_scope == validated_scope.lower())
        if validated_ver_src is not None:
            clauses.append(d.c.version_source == validated_ver_src.lower())
        if validated_search is not None:
            pattern = f"%{escape_like_pattern(validated_search)}%"
            clauses.append(
                or_(
                    d.c.package_name.ilike(pattern, escape="\\"),
                    d.c.normalized_name.ilike(pattern, escape="\\"),
                )
            )

        total = int(db.scalar(select(func.count(d.c.id)).where(*clauses)) or 0)

        sort_map = {
            "package_name": d.c.normalized_name,
            "ecosystem": d.c.ecosystem,
            "resolved_version": d.c.resolved_version,
            "dependency_depth": d.c.dependency_depth,
            "dependency_scope": d.c.dependency_scope,
        }
        primary_col = sort_map[sort_by]
        primary_expr = (
            primary_col.desc().nulls_last()
            if sort_order == "desc"
            else primary_col.asc().nulls_last()
        )
        order_clauses: list[Any] = [primary_expr]
        if sort_by != "package_name":
            order_clauses.append(d.c.normalized_name.asc())
        order_clauses.append(d.c.id.asc())

        rows = db.execute(
            select(d).where(*clauses).order_by(*order_clauses).limit(limit).offset(offset)
        ).mappings().all()

        return GitHubRepositoryDependencyListResponse(
            repository_id=repo_id,
            has_source_snapshot=True,
            analyzed=True,
            sync_id=ctx["sync_id"],
            commit_sha=ctx["commit_sha"],
            branch=ctx["branch"],
            dependency_run_id=ctx["dependency_run_id"],
            analyzer_version=ctx["analyzer_version"],
            total=total,
            limit=limit,
            offset=offset,
            items=[_row_to_dep_item(row) for row in rows],
        )

    @staticmethod
    def get_dependency_detail(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        dep_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
    ) -> GitHubRepositoryDependencyDetailResponse:
        ctx, has_source_snapshot, analyzed = _resolve_owned_dep_ctx(
            db, owner_id=owner_id, repo_id=repo_id, sync_id=sync_id
        )
        if not has_source_snapshot or not analyzed:
            raise GitHubResourceNotFoundError(
                "Requested repository dependency was not found in an analyzed active snapshot."
            )

        run_id = ctx["dependency_run_id"]
        active_sync_id = ctx["sync_id"]
        d = GitHubRepositoryDependency.__table__
        e = GitHubRepositoryDependencyEdge.__table__

        dep_row = db.execute(
            select(d).where(
                d.c.id == dep_id,
                d.c.dependency_run_id == run_id,
                d.c.sync_id == active_sync_id,
                d.c.repository_id == repo_id,
                d.c.owner_id == owner_id,
            )
        ).mappings().first()
        if dep_row is None:
            raise GitHubResourceNotFoundError(
                "Requested repository dependency was not found in the active snapshot."
            )

        parent_rows = db.execute(
            select(
                d.c.id,
                d.c.ecosystem,
                d.c.package_name,
                d.c.normalized_name,
                d.c.resolved_version,
                d.c.dependency_depth,
                d.c.dependency_scope,
                e.c.relationship_type,
            )
            .select_from(
                e.join(
                    d,
                    and_(
                        d.c.id == e.c.parent_dependency_id,
                        d.c.dependency_run_id == e.c.dependency_run_id,
                        d.c.sync_id == e.c.sync_id,
                        d.c.repository_id == e.c.repository_id,
                        d.c.owner_id == e.c.owner_id,
                    ),
                )
            )
            .where(
                e.c.child_dependency_id == dep_id,
                e.c.dependency_run_id == run_id,
                e.c.sync_id == active_sync_id,
                e.c.repository_id == repo_id,
                e.c.owner_id == owner_id,
            )
            .order_by(d.c.normalized_name.asc(), d.c.id.asc())
        ).mappings().all()

        child_rows = db.execute(
            select(
                d.c.id,
                d.c.ecosystem,
                d.c.package_name,
                d.c.normalized_name,
                d.c.resolved_version,
                d.c.dependency_depth,
                d.c.dependency_scope,
                e.c.relationship_type,
            )
            .select_from(
                e.join(
                    d,
                    and_(
                        d.c.id == e.c.child_dependency_id,
                        d.c.dependency_run_id == e.c.dependency_run_id,
                        d.c.sync_id == e.c.sync_id,
                        d.c.repository_id == e.c.repository_id,
                        d.c.owner_id == e.c.owner_id,
                    ),
                )
            )
            .where(
                e.c.parent_dependency_id == dep_id,
                e.c.dependency_run_id == run_id,
                e.c.sync_id == active_sync_id,
                e.c.repository_id == repo_id,
                e.c.owner_id == owner_id,
            )
            .order_by(d.c.normalized_name.asc(), d.c.id.asc())
        ).mappings().all()

        return GitHubRepositoryDependencyDetailResponse(
            repository_id=repo_id,
            sync_id=active_sync_id,
            commit_sha=ctx["commit_sha"],
            branch=ctx["branch"],
            dependency_run_id=run_id,
            analyzer_version=ctx["analyzer_version"],
            id=dep_row["id"],
            ecosystem=dep_row["ecosystem"],
            package_name=dep_row["package_name"],
            normalized_name=dep_row["normalized_name"],
            declared_requirement=dep_row["declared_requirement"],
            resolved_version=dep_row["resolved_version"],
            version_source=dep_row["version_source"],
            dependency_depth=dep_row["dependency_depth"],
            dependency_scope=dep_row["dependency_scope"],
            relationship_source=dep_row["relationship_source"],
            manifest_file_id=dep_row["manifest_file_id"],
            lockfile_file_id=dep_row["lockfile_file_id"],
            manifest_path=dep_row["manifest_path"],
            lockfile_path=dep_row["lockfile_path"],
            extra_metadata=dict(dep_row["extra_metadata"] or {}),
            created_at=dep_row["created_at"],
            parents=[GitHubDependencyRelatedItem(**dict(r)) for r in parent_rows],
            children=[GitHubDependencyRelatedItem(**dict(r)) for r in child_rows],
        )

    @staticmethod
    def get_dependency_graph(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
        ecosystem: str | None = None,
        max_nodes: int | None = None,
    ) -> GitHubRepositoryDependencyGraphResponse:
        settings = get_settings()
        cap = settings.github_dep_graph_default_max_nodes if max_nodes is None else max_nodes
        if cap < 1 or cap > settings.github_dep_graph_max_nodes:
            raise GitHubInvalidPathError(
                f"max_nodes must be between 1 and {settings.github_dep_graph_max_nodes} (GITHUB_INVALID_PATH)."
            )
        validated_eco = _validate_filter_token(ecosystem, field_name="ecosystem", max_length=32)

        ctx, has_source_snapshot, analyzed = _resolve_owned_dep_ctx(
            db, owner_id=owner_id, repo_id=repo_id, sync_id=sync_id
        )
        if not has_source_snapshot or not analyzed:
            return GitHubRepositoryDependencyGraphResponse(
                repository_id=repo_id,
                has_source_snapshot=has_source_snapshot,
                analyzed=False,
                sync_id=ctx["sync_id"] if has_source_snapshot else None,
                commit_sha=ctx["commit_sha"] if has_source_snapshot else None,
                branch=ctx["branch"] if has_source_snapshot else None,
            )

        run_id = ctx["dependency_run_id"]
        active_sync_id = ctx["sync_id"]
        d = GitHubRepositoryDependency.__table__
        e = GitHubRepositoryDependencyEdge.__table__

        node_clauses: list[Any] = [
            d.c.dependency_run_id == run_id,
            d.c.sync_id == active_sync_id,
            d.c.repository_id == repo_id,
            d.c.owner_id == owner_id,
        ]
        if validated_eco is not None:
            node_clauses.append(func.lower(d.c.ecosystem) == validated_eco.lower())

        depth_priority = case(
            (d.c.dependency_depth == DEPTH_DIRECT, 0),
            (d.c.dependency_depth == DEPTH_TRANSITIVE, 1),
            else_=2,
        )
        node_rows = db.execute(
            select(d)
            .where(*node_clauses)
            .order_by(depth_priority.asc(), d.c.normalized_name.asc(), d.c.id.asc())
            .limit(cap)
        ).mappings().all()

        node_ids = [row["id"] for row in node_rows]
        edges: list[GitHubDependencyEdgeItem] = []
        if node_ids:
            edge_rows = db.execute(
                select(
                    e.c.parent_dependency_id,
                    e.c.child_dependency_id,
                    e.c.relationship_type,
                )
                .where(
                    e.c.dependency_run_id == run_id,
                    e.c.sync_id == active_sync_id,
                    e.c.repository_id == repo_id,
                    e.c.owner_id == owner_id,
                    e.c.parent_dependency_id.in_(node_ids),
                    e.c.child_dependency_id.in_(node_ids),
                )
                .order_by(
                    e.c.parent_dependency_id.asc(),
                    e.c.child_dependency_id.asc(),
                    e.c.relationship_type.asc(),
                )
            ).mappings().all()
            edges = [GitHubDependencyEdgeItem(**dict(er)) for er in edge_rows]

        total_nodes_in_run = int(ctx["total_dependencies_count"] or 0)
        total_edges_in_run = int(ctx["edges_count"] or 0)
        filtered_node_count = int(
            db.scalar(select(func.count(d.c.id)).where(*node_clauses)) or 0
        )

        return GitHubRepositoryDependencyGraphResponse(
            repository_id=repo_id,
            has_source_snapshot=True,
            analyzed=True,
            sync_id=active_sync_id,
            commit_sha=ctx["commit_sha"],
            branch=ctx["branch"],
            dependency_run_id=run_id,
            analyzer_version=ctx["analyzer_version"],
            total_nodes_in_run=total_nodes_in_run,
            total_edges_in_run=total_edges_in_run,
            returned_nodes=len(node_rows),
            returned_edges=len(edges),
            truncated=(
                filtered_node_count > len(node_rows)
                or (validated_eco is None and total_edges_in_run > len(edges))
            ),
            nodes=[_row_to_dep_item(row) for row in node_rows],
            edges=edges,
        )
