import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
    EmbeddingValidationError,
)
from app.ai.vector_store import (
    QdrantVectorStore,
    VectorStoreCompatibilityError,
    VectorStoreConnectionError,
    VectorStoreOperationError,
)
from app.core.config import Settings, get_settings
from app.ingestion.embedding_pipeline import EmbeddingPipeline
from app.ingestion.extractors.base import ExtractionError, OCRRequiredError
from app.ingestion.pipeline import EXTRACTABLE_FILE_TYPES, IngestionPipeline
from app.models.document import Document
from app.models.ingestion import DocumentProcessingJob
from app.services.storage_service import StorageBackend, StorageError

ACTIVE_JOB_STATUSES = ("queued", "processing")
JOB_TYPE_EXTRACTION = "extraction"
JOB_TYPE_EMBEDDING = "embedding"


class DuplicateActiveJobError(Exception):
    """Raised when a retry is requested while a document already has an active job."""


class ProcessingJobManager:
    """Manages durable job creation, atomic claiming, lease recovery, and retries."""

    @staticmethod
    def is_extractable(document: Document) -> bool:
        return document.file_type.upper() in EXTRACTABLE_FILE_TYPES

    @staticmethod
    def get_latest_job_for_document(
        db: Session,
        document_id: uuid.UUID,
        *,
        job_type: str | None = None,
    ) -> DocumentProcessingJob | None:
        stmt = select(DocumentProcessingJob).where(
            DocumentProcessingJob.document_id == document_id
        )
        if job_type is not None:
            stmt = stmt.where(DocumentProcessingJob.job_type == job_type)
        return db.scalar(
            stmt.order_by(DocumentProcessingJob.created_at.desc()).limit(1)
        )

    @staticmethod
    def get_active_job_for_document(
        db: Session,
        document_id: uuid.UUID,
        *,
        job_type: str = JOB_TYPE_EXTRACTION,
    ) -> DocumentProcessingJob | None:
        return db.scalar(
            select(DocumentProcessingJob).where(
                DocumentProcessingJob.document_id == document_id,
                DocumentProcessingJob.job_type == job_type,
                DocumentProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
            )
        )

    def enqueue_job(
        self,
        db: Session,
        document: Document,
        *,
        job_type: str = JOB_TYPE_EXTRACTION,
        max_attempts: int | None = None,
        raise_if_active: bool = False,
        commit: bool = True,
    ) -> DocumentProcessingJob:
        settings = get_settings()
        existing = self.get_active_job_for_document(
            db, document.id, job_type=job_type
        )
        if existing is not None:
            if raise_if_active:
                raise DuplicateActiveJobError(
                    f"Document already has an active queued or processing {job_type} job."
                )
            return existing

        job = DocumentProcessingJob(
            document_id=document.id,
            user_id=document.owner_id,
            project_id=document.project_id,
            job_type=job_type,
            status="queued",
            attempt_count=0,
            max_attempts=max_attempts or settings.ingestion_job_max_attempts,
        )
        self._apply_document_status(document, job_type=job_type, target_status="queued")
        db.add(job)

        try:
            if commit:
                db.commit()
                db.refresh(job)
            else:
                db.flush()
        except IntegrityError as exc:
            db.rollback()
            existing_after_race = self.get_active_job_for_document(
                db, document.id, job_type=job_type
            )
            if existing_after_race is not None:
                if raise_if_active:
                    raise DuplicateActiveJobError(
                        f"Document already has an active {job_type} job."
                    ) from exc
                return existing_after_race
            raise

        return job

    def recover_expired_jobs(
        self, db: Session, *, now: datetime | None = None
    ) -> int:
        """Requeue or fail jobs whose worker lease expired after a crash."""
        current = now or datetime.now(timezone.utc)
        expired_jobs = list(
            db.scalars(
                select(DocumentProcessingJob)
                .where(
                    DocumentProcessingJob.status == "processing",
                    DocumentProcessingJob.locked_until.is_not(None),
                    DocumentProcessingJob.locked_until < current,
                )
                .with_for_update(skip_locked=True)
            ).all()
        )
        if not expired_jobs:
            return 0

        recovered = 0
        for job in expired_jobs:
            doc = db.get(Document, job.document_id)
            job.worker_id = None
            job.locked_until = None
            job.heartbeat_at = None

            if job.attempt_count < job.max_attempts:
                job.status = "queued"
                job.next_retry_at = current
                job.error_code = "WORKER_LEASE_EXPIRED"
                job.error_message = (
                    "Previous worker lease expired before completion; job re-queued."
                )
                if doc is not None:
                    self._apply_document_status(
                        doc,
                        job_type=job.job_type,
                        target_status="queued",
                        error_code=job.error_code,
                    )
            else:
                job.status = "failed"
                job.completed_at = current
                job.error_code = "MAX_RETRIES_EXCEEDED"
                job.error_message = (
                    "Worker lease expired and maximum retry attempts were exhausted."
                )
                if doc is not None:
                    self._apply_document_status(
                        doc,
                        job_type=job.job_type,
                        target_status="failed",
                        error_code=job.error_code,
                    )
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
        job_type: str | None = None,
    ) -> DocumentProcessingJob | None:
        """Atomically claim one eligible queued job using SELECT FOR UPDATE SKIP LOCKED."""
        current = now or datetime.now(timezone.utc)
        stmt = select(DocumentProcessingJob).where(
            DocumentProcessingJob.status == "queued",
            or_(
                DocumentProcessingJob.next_retry_at.is_(None),
                DocumentProcessingJob.next_retry_at <= current,
            ),
        )
        if job_type is not None:
            stmt = stmt.where(DocumentProcessingJob.job_type == job_type)
        job = db.scalar(
            stmt.order_by(DocumentProcessingJob.created_at.asc())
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

        doc = db.get(Document, job.document_id)
        if doc is not None:
            self._apply_document_status(
                doc, job_type=job.job_type, target_status="processing"
            )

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
    ) -> bool:
        current = datetime.now(timezone.utc)
        res = db.execute(
            update(DocumentProcessingJob)
            .where(
                DocumentProcessingJob.id == job_id,
                DocumentProcessingJob.status == "processing",
                DocumentProcessingJob.worker_id == worker_id,
            )
            .values(
                heartbeat_at=current,
                locked_until=current + timedelta(seconds=lease_seconds),
            )
        )
        db.commit()
        return (res.rowcount or 0) > 0

    def process_claimed_job(
        self,
        db: Session,
        job_id: uuid.UUID,
        *,
        worker_id: str,
        storage: StorageBackend | None = None,
        pipeline: IngestionPipeline | None = None,
        embedding_pipeline: EmbeddingPipeline | None = None,
        vector_store: QdrantVectorStore | None = None,
        settings: Settings | None = None,
    ) -> DocumentProcessingJob:
        job = db.get(DocumentProcessingJob, job_id)
        if job is None:
            raise ValueError("Claimed job does not exist.")
        if job.status != "processing" or job.worker_id != worker_id:
            return job

        doc = db.get(Document, job.document_id)
        now = datetime.now(timezone.utc)
        if doc is None:
            job.status = "cancelled"
            job.completed_at = now
            job.worker_id = None
            job.locked_until = None
            job.error_code = "DOCUMENT_DELETED"
            job.error_message = "Associated document no longer exists."
            db.commit()
            return job

        active_settings = settings or get_settings()

        if job.job_type == JOB_TYPE_EMBEDDING:
            return self._process_embedding_job(
                db,
                job=job,
                doc=doc,
                embedding_pipeline=embedding_pipeline,
                vector_store=vector_store,
                settings=active_settings,
            )

        active_pipeline = pipeline or IngestionPipeline(storage=storage)

        try:
            active_pipeline.run(db, doc)
            completed_at = datetime.now(timezone.utc)
            job.status = "completed"
            job.completed_at = completed_at
            job.worker_id = None
            job.locked_until = None
            job.error_code = None
            job.error_message = None
            doc.processing_status = "completed"

            if active_settings.embedding_enabled:
                self.enqueue_job(
                    db,
                    doc,
                    job_type=JOB_TYPE_EMBEDDING,
                    commit=False,
                )

            db.commit()
            db.refresh(job)
            return job

        except OCRRequiredError as exc:
            db.rollback()
            return self._record_terminal_failure(
                db,
                job_id=job_id,
                doc_id=doc.id,
                target_status="requires_ocr",
                error_code=exc.error_code,
                error_message=exc.message,
            )

        except ExtractionError as exc:
            db.rollback()
            return self._record_terminal_failure(
                db,
                job_id=job_id,
                doc_id=doc.id,
                target_status="failed",
                error_code=exc.error_code,
                error_message=exc.message,
            )

        except (StorageError, OSError, SQLAlchemyError) as exc:
            db.rollback()
            return self._record_transient_failure(
                db,
                job_id=job_id,
                doc_id=doc.id,
                error_code="TRANSIENT_PROCESSING_ERROR",
                error_message=self._safe_error_message(exc),
            )

        except Exception:
            db.rollback()
            return self._record_transient_failure(
                db,
                job_id=job_id,
                doc_id=doc.id,
                error_code="UNEXPECTED_PROCESSING_ERROR",
                error_message="Unexpected error during document processing.",
            )

    def _process_embedding_job(
        self,
        db: Session,
        *,
        job: DocumentProcessingJob,
        doc: Document,
        embedding_pipeline: EmbeddingPipeline | None,
        vector_store: QdrantVectorStore | None,
        settings: Settings,
    ) -> DocumentProcessingJob:
        active_pipeline = embedding_pipeline or EmbeddingPipeline(
            vector_store=vector_store,
            settings=settings,
        )
        try:
            active_pipeline.run(db, doc)
            completed_at = datetime.now(timezone.utc)
            job.status = "completed"
            job.completed_at = completed_at
            job.worker_id = None
            job.locked_until = None
            job.error_code = None
            job.error_message = None
            db.commit()
            db.refresh(job)
            return job

        except (
            EmbeddingDisabledError,
            EmbeddingConfigurationError,
            EmbeddingProviderNotConfiguredError,
            EmbeddingValidationError,
            ProviderAuthenticationError,
            InvalidAIRequestError,
            VectorStoreCompatibilityError,
        ) as exc:
            db.rollback()
            return self._record_terminal_failure(
                db,
                job_id=job.id,
                doc_id=doc.id,
                target_status="failed",
                error_code=exc.error_code,
                error_message=exc.message,
            )

        except (
            ProviderRateLimitError,
            ProviderTimeoutError,
            ProviderUnavailableError,
            VectorStoreConnectionError,
            VectorStoreOperationError,
        ) as exc:
            db.rollback()
            return self._record_transient_failure(
                db,
                job_id=job.id,
                doc_id=doc.id,
                error_code=exc.error_code,
                error_message=exc.message,
            )

        except (OSError, SQLAlchemyError) as exc:
            db.rollback()
            return self._record_transient_failure(
                db,
                job_id=job.id,
                doc_id=doc.id,
                error_code="TRANSIENT_EMBEDDING_ERROR",
                error_message=self._safe_error_message(exc),
            )

        except Exception:
            db.rollback()
            return self._record_transient_failure(
                db,
                job_id=job.id,
                doc_id=doc.id,
                error_code="UNEXPECTED_EMBEDDING_ERROR",
                error_message="Unexpected error during document embedding.",
            )

    @staticmethod
    def _safe_error_message(exc: Exception) -> str:
        if isinstance(exc, StorageError):
            return "Storage read failure during processing."
        if isinstance(exc, OSError):
            return "Temporary filesystem I/O failure during processing."
        if isinstance(exc, SQLAlchemyError):
            return "Database persistence error during processing."
        return "Document processing error."

    @staticmethod
    def _apply_document_status(
        doc: Document,
        *,
        job_type: str,
        target_status: str,
        error_code: str | None = None,
    ) -> None:
        if job_type == JOB_TYPE_EMBEDDING:
            doc.embedding_status = target_status
            if target_status == "failed":
                doc.embedding_error_code = error_code[:64] if error_code else None
            elif target_status in {"queued", "processing", "completed"}:
                doc.embedding_error_code = error_code[:64] if error_code else None
        else:
            doc.processing_status = target_status

    @classmethod
    def _record_terminal_failure(
        cls,
        db: Session,
        *,
        job_id: uuid.UUID,
        doc_id: uuid.UUID,
        target_status: str,
        error_code: str,
        error_message: str,
    ) -> DocumentProcessingJob:
        now = datetime.now(timezone.utc)
        job = db.get(DocumentProcessingJob, job_id)
        doc = db.get(Document, doc_id)
        assert job is not None
        job.status = target_status
        job.completed_at = now
        job.worker_id = None
        job.locked_until = None
        job.error_code = error_code[:64]
        job.error_message = error_message[:500]
        if doc is not None:
            cls._apply_document_status(
                doc,
                job_type=job.job_type,
                target_status=target_status,
                error_code=job.error_code,
            )
        db.commit()
        db.refresh(job)
        return job

    @classmethod
    def _record_transient_failure(
        cls,
        db: Session,
        *,
        job_id: uuid.UUID,
        doc_id: uuid.UUID,
        error_code: str,
        error_message: str,
    ) -> DocumentProcessingJob:
        now = datetime.now(timezone.utc)
        job = db.get(DocumentProcessingJob, job_id)
        doc = db.get(Document, doc_id)
        assert job is not None

        job.worker_id = None
        job.locked_until = None
        job.heartbeat_at = None
        job.error_code = error_code[:64]
        job.error_message = error_message[:500]

        if job.attempt_count < job.max_attempts:
            backoff_seconds = min(300, 2 ** max(1, job.attempt_count))
            job.status = "queued"
            job.next_retry_at = now + timedelta(seconds=backoff_seconds)
            if doc is not None:
                cls._apply_document_status(
                    doc,
                    job_type=job.job_type,
                    target_status="queued",
                    error_code=job.error_code,
                )
        else:
            job.status = "failed"
            job.completed_at = now
            if doc is not None:
                cls._apply_document_status(
                    doc,
                    job_type=job.job_type,
                    target_status="failed",
                    error_code=job.error_code,
                )

        db.commit()
        db.refresh(job)
        return job
