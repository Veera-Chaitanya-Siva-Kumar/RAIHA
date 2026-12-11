import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.ingestion.jobs.manager import (
    DuplicateActiveJobError,
    ProcessingJobManager,
)
from app.ingestion.jobs.worker import IngestionWorker
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentExtraction,
    DocumentProcessingJob,
)
from app.models.user import User
from app.services.storage_service import LocalStorageBackend, StorageError
from tests.synthetic_docs import (
    build_image_only_pdf,
    build_synthetic_docx,
    build_synthetic_pdf,
)


def _create_user_and_doc(
    db: Session,
    storage: LocalStorageBackend,
    source_path: Path,
    *,
    file_type: str,
    mime_type: str,
    email: str | None = None,
) -> tuple[User, Document]:
    user = User(
        full_name="Worker Tester",
        email=email or f"worker-{uuid.uuid4().hex[:8]}@raiha.ai",
        hashed_password=hash_password("RaihaSecure123"),
        role="developer",
    )
    db.add(user)
    db.flush()

    raw_bytes = source_path.read_bytes()
    key = f"{user.id}/2026/12/{uuid.uuid4().hex}{source_path.suffix}"
    rel_path = storage.save_bytes(key, raw_bytes)

    doc = Document(
        filename=Path(rel_path).name,
        original_filename=source_path.name,
        file_type=file_type,
        mime_type=mime_type,
        file_size=len(raw_bytes),
        storage_path=rel_path,
        owner_id=user.id,
        processing_status="pending",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return user, doc


def test_worker_processes_pdf_and_docx_idempotently(test_engine, db_session, tmp_path):
    storage = LocalStorageBackend(tmp_path / "vault")
    pdf_file = build_synthetic_pdf(
        tmp_path / "spec.pdf",
        ["First page of RAIHA specification.", "Second page with architecture notes."],
        title="RAIHA Spec",
    )
    _, doc = _create_user_and_doc(
        db_session,
        storage,
        pdf_file,
        file_type="PDF",
        mime_type="application/pdf",
    )

    manager = ProcessingJobManager()
    job1 = manager.enqueue_job(db_session, doc)
    assert job1.status == "queued"
    assert doc.processing_status == "queued"

    # Duplicate active job prevention
    assert manager.enqueue_job(db_session, doc).id == job1.id
    with pytest.raises(DuplicateActiveJobError):
        manager.enqueue_job(db_session, doc, raise_if_active=True)

    SessionFactory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    base_settings = get_settings()
    extraction_only_settings = Settings(
        database_url=base_settings.database_url,
        test_database_url=base_settings.test_database_url,
        jwt_secret_key=base_settings.jwt_secret_key,
        embedding_enabled=False,
        _env_file=None,
    )
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        settings=extraction_only_settings,
        worker_id="test-worker-1",
    )
    assert worker.run_once() is True
    assert worker.run_once() is False

    db_session.expire_all()
    refreshed_doc = db_session.get(Document, doc.id)
    refreshed_job = db_session.get(DocumentProcessingJob, job1.id)
    assert refreshed_doc.processing_status == "completed"
    assert refreshed_job.status == "completed"
    assert refreshed_job.attempt_count == 1
    assert refreshed_job.completed_at is not None

    extraction = db_session.scalar(
        select(DocumentExtraction).where(DocumentExtraction.document_id == doc.id)
    )
    chunks_first = list(
        db_session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == doc.id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )
    assert extraction is not None
    assert extraction.page_count == 2
    assert len(chunks_first) >= 1

    # Re-run / retry replaces extraction & chunks idempotently without duplicates
    job2 = manager.enqueue_job(db_session, refreshed_doc)
    assert job2.id != job1.id
    assert worker.run_once() is True

    db_session.expire_all()
    chunks_after = list(
        db_session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == doc.id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )
    assert len(chunks_after) == len(chunks_first)
    assert [c.id for c in chunks_after] == [c.id for c in chunks_first]

    # Verify DOCX worker processing too
    docx_file = build_synthetic_docx(
        tmp_path / "design.docx",
        heading="Design",
        paragraphs=["Clean layered architecture."],
    )
    _, docx_doc = _create_user_and_doc(
        db_session,
        storage,
        docx_file,
        file_type="DOCX",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    manager.enqueue_job(db_session, docx_doc)
    assert worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(Document, docx_doc.id).processing_status == "completed"


def test_skip_locked_prevents_concurrent_double_claim(test_engine, db_session, tmp_path):
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("Concurrent locking test document.", encoding="utf-8")
    _, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )

    manager = ProcessingJobManager()
    manager.enqueue_job(db_session, doc)

    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    with SessionFactory() as s1, SessionFactory() as s2:
        # Hold transaction open on s1 before commit by manually executing FOR UPDATE SKIP LOCKED
        c1 = s1.scalar(
            select(DocumentProcessingJob)
            .where(DocumentProcessingJob.status == "queued")
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        c2 = s2.scalar(
            select(DocumentProcessingJob)
            .where(DocumentProcessingJob.status == "queued")
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        assert c1 is not None
        assert c2 is None
        s1.rollback()
        s2.rollback()


def test_transient_retries_max_attempts_and_permanent_ocr_status(
    test_engine, db_session, tmp_path
):
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "transient.txt"
    txt_file.write_text("Retry test payload.", encoding="utf-8")
    _, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )

    class FlakyStorage(LocalStorageBackend):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.fail = True

        def open_path(self, storage_key: str) -> Path:
            if self.fail:
                raise StorageError("Simulated transient I/O outage")
            return super().open_path(storage_key)

    flaky = FlakyStorage(tmp_path / "vault")
    manager = ProcessingJobManager()
    job = manager.enqueue_job(db_session, doc, max_attempts=2)

    # Attempt 1 fails transiently -> re-queued with backoff
    claimed1 = manager.claim_next_job(db_session, worker_id="w-1")
    assert claimed1 is not None
    manager.process_claimed_job(db_session, claimed1.id, worker_id="w-1", storage=flaky)
    db_session.expire_all()
    job_after_1 = db_session.get(DocumentProcessingJob, job.id)
    assert job_after_1.status == "queued"
    assert job_after_1.attempt_count == 1
    assert job_after_1.error_code == "TRANSIENT_PROCESSING_ERROR"

    # Make retry immediately eligible and exhaust max_attempts=2 -> permanent failed
    job_after_1.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    claimed2 = manager.claim_next_job(db_session, worker_id="w-1")
    assert claimed2 is not None
    manager.process_claimed_job(db_session, claimed2.id, worker_id="w-1", storage=flaky)
    db_session.expire_all()
    job_after_2 = db_session.get(DocumentProcessingJob, job.id)
    assert job_after_2.status == "failed"
    assert job_after_2.attempt_count == 2
    assert db_session.get(Document, doc.id).processing_status == "failed"

    # Scanned/image-only PDF -> terminal requires_ocr without retries
    scanned = build_image_only_pdf(tmp_path / "scan.pdf")
    _, scan_doc = _create_user_and_doc(
        db_session, storage, scanned, file_type="PDF", mime_type="application/pdf"
    )
    scan_job = manager.enqueue_job(db_session, scan_doc, max_attempts=3)
    claimed_scan = manager.claim_next_job(db_session, worker_id="w-1")
    assert claimed_scan is not None
    manager.process_claimed_job(
        db_session, claimed_scan.id, worker_id="w-1", storage=storage
    )
    db_session.expire_all()
    refreshed_scan_job = db_session.get(DocumentProcessingJob, scan_job.id)
    assert refreshed_scan_job.status == "requires_ocr"
    assert refreshed_scan_job.attempt_count == 1
    assert db_session.get(Document, scan_doc.id).processing_status == "requires_ocr"


def test_crash_recovery_requeues_expired_worker_lease_and_completes(
    test_engine, db_session, tmp_path
):
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "crash_recovery.txt"
    txt_file.write_text("Survives worker restart cleanly.", encoding="utf-8")
    _, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )

    manager = ProcessingJobManager()
    job = manager.enqueue_job(db_session, doc, max_attempts=3)

    # Simulate worker-crashed claiming job and dying before completion
    claimed = manager.claim_next_job(db_session, worker_id="crashed-worker", lease_seconds=30)
    assert claimed is not None
    assert claimed.status == "processing"

    # Expire lease in DB to simulate worker crash timeout
    claimed.locked_until = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    SessionFactory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    base_settings = get_settings()
    extraction_only_settings = Settings(
        database_url=base_settings.database_url,
        test_database_url=base_settings.test_database_url,
        jwt_secret_key=base_settings.jwt_secret_key,
        embedding_enabled=False,
        _env_file=None,
    )
    new_worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        settings=extraction_only_settings,
        worker_id="recovered-worker",
    )
    assert new_worker.run_once() is True

    db_session.expire_all()
    final_job = db_session.get(DocumentProcessingJob, job.id)
    assert final_job.status == "completed"
    assert final_job.attempt_count == 2
    assert db_session.get(Document, doc.id).processing_status == "completed"


def test_worker_graceful_shutdown_flag():
    worker = IngestionWorker(worker_id="signal-test")
    assert worker.should_stop is False
    worker.request_shutdown()
    assert worker.should_stop is True
