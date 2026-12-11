"""Stage 2C-3 repository classification service (snapshot-pinned, zero GitHub network calls)."""

from __future__ import annotations

import hashlib
import logging
import posixpath
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.github.classifier.engine import RepositoryClassificationEngine
from app.github.classifier.models import ClassifiableFileInput, FileClassificationResult
from app.github.classifier.rules import AMBIGUOUS_EXTENSIONS
from app.github.classifier.stack_detector import is_manifest_or_stack_file
from app.github.exceptions import GitHubClassificationRequiresSourcesError
from app.github.job_manager import GitHubSyncJobManager, _CancelledSyncError
from app.github.schemas import (
    GitHubLanguageBreakdownItem,
    GitHubRepositoryClassificationResponse,
    GitHubTechSignalItem,
)
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
    GitHubSyncJob,
)
from app.services.storage_service import LocalStorageBackend

logger = logging.getLogger("raiha.github.classification")

_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _split_ext(path: str) -> tuple[str, str]:
    return posixpath.splitext(posixpath.basename(path).lower())


def _to_classifiable_input(row: GitHubRepositoryFile) -> ClassifiableFileInput:
    return ClassifiableFileInput(
        file_id=row.id,
        path=row.path,
        git_mode=row.git_mode,
        size_bytes=row.size_bytes,
        sanitized_size_bytes=row.sanitized_size_bytes,
        is_binary=row.is_binary,
        is_symlink=row.is_symlink,
        is_submodule=row.is_submodule,
        encoding=row.encoding,
        retrieval_status=row.retrieval_status,
        redaction_status=row.redaction_status,
        skip_reason=row.skip_reason,
        sanitized_storage_key=row.sanitized_storage_key,
        sanitized_sha256=row.sanitized_sha256,
    )


class RepositoryClassificationService:
    """Executes Stage 2C deterministic classification over persisted Stage 2B snapshots."""

    def __init__(
        self,
        *,
        job_manager: GitHubSyncJobManager | None = None,
        storage: LocalStorageBackend | None = None,
        engine: RepositoryClassificationEngine | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.job_manager = job_manager or GitHubSyncJobManager()
        self.storage = storage or LocalStorageBackend(self.settings.resolved_storage_path)
        self.engine = engine or RepositoryClassificationEngine(
            classifier_version=self.settings.github_sync_classifier_version,
            header_max_bytes=self.settings.github_sync_classify_header_bytes,
            manifest_max_bytes=self.settings.github_sync_classify_manifest_max_bytes,
        )

    @staticmethod
    def build_classification_response(
        db: Session, *, repo: GitHubRepository
    ) -> GitHubRepositoryClassificationResponse:
        """Build classification response strictly for repo.active_sync_id (never stale)."""
        active_sync_id = repo.active_sync_id
        if active_sync_id is None:
            return GitHubRepositoryClassificationResponse(
                classified=False,
                repository_id=repo.id,
                sync_id=None,
                status="not_classified",
            )

        run = db.scalar(
            select(GitHubRepositoryClassificationRun).where(
                GitHubRepositoryClassificationRun.sync_id == active_sync_id,
                GitHubRepositoryClassificationRun.repository_id == repo.id,
                GitHubRepositoryClassificationRun.owner_id == repo.owner_id,
                GitHubRepositoryClassificationRun.is_active.is_(True),
            )
        )
        if run is None:
            return GitHubRepositoryClassificationResponse(
                classified=False,
                repository_id=repo.id,
                sync_id=active_sync_id,
                status="not_classified",
            )

        return GitHubRepositoryClassificationResponse(
            classified=True,
            repository_id=repo.id,
            sync_id=run.sync_id,
            commit_sha=run.commit_sha,
            classifier_version=run.classifier_version,
            status=run.status,
            primary_language=run.primary_language,
            byte_metric_basis=run.byte_metric_basis,
            sanitized_bytes_classified=run.sanitized_bytes_classified,
            language_breakdown=[
                GitHubLanguageBreakdownItem(**item)
                for item in (run.language_breakdown or [])
            ],
            category_breakdown=dict(run.category_breakdown or {}),
            detected_frameworks=[
                GitHubTechSignalItem(**item)
                for item in (run.detected_frameworks or [])
            ],
            detected_runtimes=[
                GitHubTechSignalItem(**item)
                for item in (run.detected_runtimes or [])
            ],
            detected_build_tools=[
                GitHubTechSignalItem(**item)
                for item in (run.detected_build_tools or [])
            ],
            detected_ci_infra=[
                GitHubTechSignalItem(**item)
                for item in (run.detected_ci_infra or [])
            ],
            total_files_evaluated=run.total_files_evaluated,
            classified_files_count=run.classified_files_count,
            metadata_only_files_count=run.metadata_only_files_count,
            deliberately_skipped_count=run.deliberately_skipped_count,
            blocked_or_quarantined_count=run.blocked_or_quarantined_count,
            failed_or_unclassified_count=run.failed_or_unclassified_count,
            ambiguous_files_count=run.ambiguous_files_count,
            source_files_count=run.source_files_count,
            test_files_count=run.test_files_count,
            config_files_count=run.config_files_count,
            infra_files_count=run.infra_files_count,
            doc_files_count=run.doc_files_count,
            build_files_count=run.build_files_count,
            manifest_files_count=run.manifest_files_count,
            generated_files_count=run.generated_files_count,
            partial_reasons=list(run.partial_reasons or []),
            classified_at=run.completed_at,
        )

    def execute_classification_job(
        self,
        *,
        session_factory: sessionmaker[Session],
        job_id: uuid.UUID,
        worker_id: str,
        pinned_sync_id: uuid.UUID | None = None,
        preserve_active_source_on_failure: bool = True,
    ) -> GitHubSyncJob | None:
        """Run deterministic Stage 2C classification with zero GitHub network calls."""
        staging_run_id: uuid.UUID | None = None
        target_sync_id: uuid.UUID | None = pinned_sync_id
        classifier_version = self.engine.classifier_version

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
            # Tx 1: Lock job + repository, pin snapshot, create/resume staging run, load snapshot files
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
                    raise GitHubClassificationRequiresSourcesError()

                sync_row = db.get(GitHubRepositorySync, target_sync_id)
                if (
                    sync_row is None
                    or sync_row.repository_id != repo_id
                    or sync_row.owner_id != owner_id
                    or sync_row.sync_scope == "tree_discovery"
                ):
                    raise GitHubClassificationRequiresSourcesError()

                commit_sha = sync_row.commit_sha or "empty"
                now = _utcnow()

                existing_staging = db.scalar(
                    select(GitHubRepositoryClassificationRun)
                    .where(
                        GitHubRepositoryClassificationRun.sync_id == target_sync_id,
                        GitHubRepositoryClassificationRun.status == "staging",
                    )
                    .with_for_update()
                )

                if (
                    existing_staging is not None
                    and job.attempt_count > 1
                    and existing_staging.commit_sha == commit_sha
                    and existing_staging.classifier_version == classifier_version
                ):
                    staging_run = existing_staging
                else:
                    if existing_staging is not None:
                        existing_staging.status = "failed"
                        existing_staging.is_active = False
                        existing_staging.error_code = "STALE_STAGING_RECLAIMED"
                        existing_staging.completed_at = now
                        db.flush()

                    staging_run = GitHubRepositoryClassificationRun(
                        sync_id=target_sync_id,
                        repository_id=repo_id,
                        owner_id=owner_id,
                        commit_sha=commit_sha,
                        classifier_version=classifier_version,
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
                already_done_ids = set(
                    db.scalars(
                        select(GitHubRepositoryFileClassification.file_id).where(
                            GitHubRepositoryFileClassification.classification_run_id
                            == staging_run_id
                        )
                    ).all()
                )

                all_inputs = [_to_classifiable_input(r) for r in file_rows]
                pending_inputs = [
                    item for item in all_inputs if item.file_id not in already_done_ids
                ]
                total_files = len(all_inputs)
                already_done_count = len(already_done_ids)

                job.progress_phase = "classifying_files"
                job.progress_total = total_files
                job.progress_completed = already_done_count
                db.commit()

            # Outside DB locks: batch deterministic classification + bounded storage reads
            batch_size = self.settings.github_sync_classify_batch_size
            processed_now = 0
            _checkpoint("classifying_files", already_done_count, total_files)

            for batch_start in range(0, len(pending_inputs), batch_size):
                batch = pending_inputs[batch_start : batch_start + batch_size]
                batch_values: list[dict[str, Any]] = []
                for f_input in batch:
                    res, _, _ = self.engine.classify_file(f_input, storage=self.storage)
                    batch_values.append(
                        {
                            "id": uuid.uuid4(),
                            "classification_run_id": staging_run_id,
                            "file_id": res.file_id,
                            "sync_id": target_sync_id,
                            "repository_id": repo_id,
                            "owner_id": owner_id,
                            "path": res.path[:1024],
                            "classification_status": res.classification_status,
                            "primary_language": res.primary_language,
                            "file_category": res.file_category,
                            "is_test": res.is_test,
                            "is_config": res.is_config,
                            "is_infrastructure": res.is_infrastructure,
                            "is_documentation": res.is_documentation,
                            "is_build": res.is_build,
                            "is_manifest": res.is_manifest,
                            "is_generated": res.is_generated,
                            "detection_method": res.detection_method,
                            "confidence": res.confidence,
                            "classifier_version": res.classifier_version,
                        }
                    )

                with session_factory() as db:
                    run_row = db.get(GitHubRepositoryClassificationRun, staging_run_id)
                    if run_row is None or run_row.status != "staging":
                        raise RuntimeError("Staging classification run is no longer active.")
                    if batch_values:
                        stmt = pg_insert(GitHubRepositoryFileClassification).values(
                            batch_values
                        )
                        excluded = stmt.excluded
                        upsert_stmt = stmt.on_conflict_do_update(
                            constraint="uq_gh_file_class_run_file",
                            set_={
                                "path": excluded.path,
                                "classification_status": excluded.classification_status,
                                "primary_language": excluded.primary_language,
                                "file_category": excluded.file_category,
                                "is_test": excluded.is_test,
                                "is_config": excluded.is_config,
                                "is_infrastructure": excluded.is_infrastructure,
                                "is_documentation": excluded.is_documentation,
                                "is_build": excluded.is_build,
                                "is_manifest": excluded.is_manifest,
                                "is_generated": excluded.is_generated,
                                "detection_method": excluded.detection_method,
                                "confidence": excluded.confidence,
                                "classifier_version": excluded.classifier_version,
                            },
                        )
                        db.execute(upsert_stmt)
                        db.commit()

                processed_now += len(batch)
                _checkpoint(
                    "classifying_files",
                    already_done_count + processed_now,
                    total_files,
                )

            # Aggregate summary from committed file classifications + verified manifest signals
            with session_factory() as db:
                joined_rows = db.execute(
                    select(GitHubRepositoryFileClassification, GitHubRepositoryFile)
                    .join(
                        GitHubRepositoryFile,
                        GitHubRepositoryFileClassification.file_id == GitHubRepositoryFile.id,
                    )
                    .where(
                        GitHubRepositoryFileClassification.classification_run_id
                        == staging_run_id
                    )
                    .order_by(
                        GitHubRepositoryFileClassification.path.asc(),
                        GitHubRepositoryFileClassification.file_id.asc(),
                    )
                ).all()

            persisted_results: list[FileClassificationResult] = []
            manifest_inputs: list[ClassifiableFileInput] = []
            partial_reasons: set[str] = set()

            for cls_row, file_row in joined_rows:
                _, dot_ext = _split_ext(cls_row.path)
                is_ambig = (
                    cls_row.primary_language is None
                    and dot_ext in AMBIGUOUS_EXTENSIONS
                    and file_row.retrieval_status == "retrieved"
                    and file_row.redaction_status in ("clean", "redacted")
                )
                persisted_results.append(
                    FileClassificationResult(
                        file_id=cls_row.file_id,
                        path=cls_row.path,
                        classification_status=cls_row.classification_status,
                        primary_language=cls_row.primary_language,
                        file_category=cls_row.file_category,
                        is_test=cls_row.is_test,
                        is_config=cls_row.is_config,
                        is_infrastructure=cls_row.is_infrastructure,
                        is_documentation=cls_row.is_documentation,
                        is_build=cls_row.is_build,
                        is_manifest=cls_row.is_manifest,
                        is_generated=cls_row.is_generated,
                        detection_method=cls_row.detection_method,
                        confidence=cls_row.confidence,
                        classifier_version=cls_row.classifier_version,
                        is_ambiguous=is_ambig,
                        sanitized_size_bytes=(
                            max(0, int(file_row.sanitized_size_bytes or 0))
                            if cls_row.classification_status == "classified"
                            else 0
                        ),
                    )
                )

                if (
                    file_row.retrieval_status == "retrieved"
                    and file_row.redaction_status in ("clean", "redacted")
                ):
                    is_empty = (
                        file_row.sanitized_storage_key is None
                        and file_row.sanitized_size_bytes == 0
                        and file_row.sanitized_sha256 in (None, _EMPTY_SHA256)
                    )
                    if cls_row.classification_status == "unclassified" and not is_empty:
                        if (
                            not file_row.sanitized_storage_key
                            or not file_row.sanitized_sha256
                            or not self.storage.verify_sha256(
                                file_row.sanitized_storage_key,
                                file_row.sanitized_sha256,
                            )
                        ):
                            partial_reasons.add("MISSING_OR_CORRUPT_SANITIZED_FILE")

                    if (
                        cls_row.classification_status == "classified"
                        and is_manifest_or_stack_file(file_row.path)
                    ):
                        manifest_inputs.append(_to_classifiable_input(file_row))

            signals_list = []
            for m_input in manifest_inputs:
                sig, sig_partials = self.engine.extract_manifest_signals(
                    m_input, storage=self.storage
                )
                partial_reasons.update(sig_partials)
                if sig is not None:
                    signals_list.append(sig)

            summary = self.engine.summarize_results(
                persisted_results,
                signals=signals_list,
                partial_reasons=partial_reasons,
            )

            # Tx Final: Strict acyclic lock order (job -> repo -> sync -> classification_runs)
            with session_factory() as db:
                return self._finalize_activation(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    target_sync_id=target_sync_id,
                    staging_run_id=staging_run_id,
                    summary=summary,
                )

        except _CancelledSyncError:
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="cancelled",
                    error_code="CANCELLED_BY_USER",
                    error_message="Classification was cancelled by user.",
                )
                return self.job_manager.record_cancelled(
                    db, job_id=job_id, worker_id=worker_id
                )

        except GitHubClassificationRequiresSourcesError as exc:
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="failed",
                    error_code=exc.code,
                    error_message=exc.message,
                )
                return self._record_classification_failure_preserving_snapshot(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    preserve_snapshot=preserve_active_source_on_failure,
                )

        except Exception as exc:
            logger.warning(
                "GitHub classification job %s failed unexpectedly: %s",
                job_id,
                type(exc).__name__,
            )
            with session_factory() as db:
                self._mark_staging_run_terminal(
                    db,
                    staging_run_id=staging_run_id,
                    status="failed",
                    error_code="GITHUB_CLASSIFICATION_FAILED",
                    error_message="Unexpected internal failure during repository source classification.",
                )
                return self._record_classification_failure_preserving_snapshot(
                    db,
                    job_id=job_id,
                    worker_id=worker_id,
                    error_code="GITHUB_CLASSIFICATION_FAILED",
                    error_message="Repository source classification failed; active source snapshot preserved.",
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
        summary,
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
                select(GitHubRepositoryClassificationRun)
                .where(GitHubRepositoryClassificationRun.sync_id == target_sync_id)
                .order_by(GitHubRepositoryClassificationRun.id.asc())
                .with_for_update()
            ).all()
        )
        staging_run = next((r for r in runs if r.id == staging_run_id), None)
        existing_active = next(
            (r for r in runs if r.is_active and r.id != staging_run_id), None
        )

        if staging_run is None or sync_row is None:
            raise RuntimeError("Staging classification snapshot disappeared prior to activation.")

        if job.cancel_requested:
            staging_run.status = "cancelled"
            staging_run.is_active = False
            staging_run.error_code = "CANCELLED_BY_USER"
            staging_run.error_message = "Classification was cancelled by user."
            staging_run.completed_at = now

            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "CANCELLED_BY_USER"
            job.error_message = "Classification was cancelled by user."
            repo.sync_status = self.job_manager._restored_idle_repo_status(repo)
            db.commit()
            db.refresh(job)
            return job

        staging_run.total_files_evaluated = summary.total_files_evaluated
        staging_run.classified_files_count = summary.classified_files_count
        staging_run.metadata_only_files_count = summary.metadata_only_files_count
        staging_run.deliberately_skipped_count = summary.deliberately_skipped_count
        staging_run.blocked_or_quarantined_count = summary.blocked_or_quarantined_count
        staging_run.failed_or_unclassified_count = summary.failed_or_unclassified_count
        staging_run.ambiguous_files_count = summary.ambiguous_files_count
        staging_run.source_files_count = summary.source_files_count
        staging_run.test_files_count = summary.test_files_count
        staging_run.config_files_count = summary.config_files_count
        staging_run.infra_files_count = summary.infra_files_count
        staging_run.doc_files_count = summary.doc_files_count
        staging_run.build_files_count = summary.build_files_count
        staging_run.manifest_files_count = summary.manifest_files_count
        staging_run.generated_files_count = summary.generated_files_count
        staging_run.primary_language = summary.primary_language
        staging_run.byte_metric_basis = summary.byte_metric_basis
        staging_run.sanitized_bytes_classified = summary.sanitized_bytes_classified
        staging_run.language_breakdown = [item.to_dict() for item in summary.language_breakdown]
        staging_run.category_breakdown = dict(summary.category_breakdown)
        staging_run.detected_frameworks = [item.to_dict() for item in summary.detected_frameworks]
        staging_run.detected_runtimes = [item.to_dict() for item in summary.detected_runtimes]
        staging_run.detected_build_tools = [item.to_dict() for item in summary.detected_build_tools]
        staging_run.detected_ci_infra = [item.to_dict() for item in summary.detected_ci_infra]
        staging_run.partial_reasons = list(summary.partial_reasons)
        staging_run.completed_at = now

        # Stale snapshot safeguard: never activate if active_sync_id moved to another commit/sync
        if repo.active_sync_id != target_sync_id:
            staging_run.status = "superseded"
            staging_run.is_active = False
            staging_run.error_code = "STALE_SNAPSHOT_SUPERSEDED"
            staging_run.error_message = (
                "Active repository snapshot changed before classification completed."
            )
            job.status = "completed"
            job.progress_phase = "completed"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None
            job.error_code = "STALE_SNAPSHOT_SUPERSEDED"
            job.error_message = (
                "Classification finished for an older snapshot and was not activated."
            )
            db.commit()
            db.refresh(job)
            return job

        is_partial_run = len(summary.partial_reasons) > 0
        run_status = "partially_completed" if is_partial_run else "completed"

        # Partial activation guard: partial run cannot replace an existing completed active run
        if (
            existing_active is not None
            and existing_active.status == "completed"
            and is_partial_run
        ):
            staging_run.status = "partially_completed"
            staging_run.is_active = False
            staging_run.error_code = "PARTIAL_CANNOT_REPLACE_COMPLETED"
            staging_run.error_message = (
                "Partial reclassification did not replace existing completed classification."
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

        # Atomically deactivate prior active run (if any) before activating new run
        if existing_active is not None:
            existing_active.is_active = False
            existing_active.status = "superseded"
            db.flush()

        staging_run.status = run_status
        staging_run.is_active = True
        staging_run.error_code = None
        staging_run.error_message = None

        updated_sync_summary = dict(sync_row.sync_summary or {})
        updated_sync_summary["tech_stack_detected"] = True
        updated_sync_summary["classifier_version"] = staging_run.classifier_version
        updated_sync_summary["detected_primary_language"] = summary.primary_language
        sync_row.sync_summary = updated_sync_summary

        repo_summary = dict(repo.sync_summary or {})
        repo_summary["tech_stack_detected"] = True
        repo_summary["classifier_version"] = staging_run.classifier_version
        repo_summary["detected_primary_language"] = summary.primary_language
        if summary.primary_language and not repo.primary_language:
            repo.primary_language = summary.primary_language
        repo.sync_summary = repo_summary
        repo.intelligence_level = "classified"
        repo.last_sync_error_code = None
        repo.sync_status = (
            "partially_completed"
            if (repo_summary.get("is_partial") or is_partial_run)
            else "sources_retrieved"
        )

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
            select(GitHubRepositoryClassificationRun)
            .where(GitHubRepositoryClassificationRun.id == staging_run_id)
            .with_for_update()
        )
        if run_row is not None and run_row.status == "staging":
            run_row.status = status
            run_row.is_active = False
            run_row.error_code = error_code[:64]
            run_row.error_message = error_message[:500]
            run_row.completed_at = _utcnow()
            db.flush()

    def _record_classification_failure_preserving_snapshot(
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
