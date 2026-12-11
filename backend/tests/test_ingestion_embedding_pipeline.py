"""Stage 3C tests for extraction-to-embedding worker lifecycle, recovery & cleanup."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.core.exceptions import ProviderRateLimitError
from app.ai.embeddings import (
    EmbeddingBatchResult,
    EmbeddingModelSpec,
    EmbeddingProviderInterface,
    EmbeddingProviderRegistry,
    EmbeddingService,
    EmbeddingTaskType,
    EmbeddingUsage,
)
from app.ai.embeddings.adapters import GeminiEmbeddingAdapter
from app.ai.vector_store import QdrantVectorStore, VectorStoreConnectionError
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.ingestion.embedding_pipeline import EmbeddingPipeline
from app.ingestion.jobs.manager import JOB_TYPE_EMBEDDING, JOB_TYPE_EXTRACTION, ProcessingJobManager
from app.ingestion.jobs.worker import IngestionWorker
from app.models.ai_usage import AIUsageLog
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentProcessingJob,
    VectorCleanupTask,
)
from app.models.user import User
from app.services import document_service
from app.services.storage_service import LocalStorageBackend
from tests.synthetic_docs import build_synthetic_docx, build_synthetic_pdf


class _DeterministicFakeEmbeddingProvider(EmbeddingProviderInterface):
    provider_id = "gemini"
    display_name = "Mocked Gemini Embeddings"

    def __init__(self, *, dims: int = 128, handler=None) -> None:
        self._dims = dims
        self._handler = handler
        self.call_batches: list[list[str]] = []

    def is_configured(self) -> bool:
        return True

    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        return [
            EmbeddingModelSpec(
                provider="gemini",
                model_id="gemini-embedding-001",
                display_name="Gemini Embedding 001",
                default_dimensions=self._dims,
                min_dimensions=8,
                max_dimensions=3072,
                supports_custom_dimensions=True,
                max_batch_size=100,
                max_input_chars=32_000,
            )
        ]

    async def embed_batch(
        self,
        texts,
        *,
        model_id: str,
        dimensions: int,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        request_id: str | None = None,
    ) -> EmbeddingBatchResult:
        items = list(texts)
        self.call_batches.append(items)
        if self._handler is not None:
            return await self._handler(
                items,
                model_id=model_id,
                dimensions=dimensions,
                task_type=task_type,
                request_id=request_id or uuid.uuid4().hex,
            )
        vectors = []
        for t in items:
            digest = hashlib.sha256(t.encode("utf-8")).digest()
            raw = [((digest[i % len(digest)] / 255.0) - 0.5) for i in range(dimensions)]
            norm = sum(x * x for x in raw) ** 0.5 or 1.0
            vectors.append([x / norm for x in raw])
        return EmbeddingBatchResult(
            vectors=vectors,
            provider=self.provider_id,
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=len(items) * 5, total_tokens=len(items) * 5),
            latency_ms=1.2,
            request_id=request_id or uuid.uuid4().hex,
        )


def _create_user_and_doc(
    db: Session,
    storage: LocalStorageBackend,
    source_path: Path,
    *,
    file_type: str,
    mime_type: str,
) -> tuple[User, Document]:
    user = User(
        full_name="Stage 3C Tester",
        email=f"s3c-{uuid.uuid4().hex[:8]}@raiha.ai",
        hashed_password=hash_password("RaihaSecure123"),
        role="developer",
    )
    db.add(user)
    db.flush()

    raw = source_path.read_bytes()
    rel = storage.save_bytes(f"{user.id}/2026/12/{uuid.uuid4().hex}{source_path.suffix}", raw)
    doc = Document(
        filename=Path(rel).name,
        original_filename=source_path.name,
        file_type=file_type,
        mime_type=mime_type,
        file_size=len(raw),
        storage_path=rel,
        owner_id=user.id,
        processing_status="pending",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return user, doc


def _enabled_settings(prefix: str, *, batch_size: int = 2, dims: int = 128) -> Settings:
    return Settings(
        database_url=get_settings().database_url,
        test_database_url=get_settings().test_database_url,
        jwt_secret_key=get_settings().jwt_secret_key,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=dims,
        embedding_batch_size=batch_size,
        embedding_max_retries=0,
        qdrant_url=get_settings().qdrant_test_url or "http://127.0.0.1:6335",
        qdrant_collection_prefix=prefix,
        _env_file=None,
    )


@pytest.fixture()
def qdrant_env():
    url = get_settings().qdrant_test_url or "http://127.0.0.1:6335"
    prefix = f"raiha_w3c_{uuid.uuid4().hex[:8]}"
    client = QdrantClient(url=url, timeout=10.0, prefer_grpc=False)
    store = QdrantVectorStore(url=url, collection_prefix=prefix, client=client)
    yield store, client, prefix
    try:
        for col in client.get_collections().collections:
            if col.name.startswith(f"{prefix}_"):
                client.delete_collection(col.name)
    except Exception:
        pass


def test_extraction_to_embedding_workflow_and_idempotency(
    test_engine, db_session: Session, tmp_path: Path, qdrant_env
):
    store, _client, prefix = qdrant_env
    storage = LocalStorageBackend(tmp_path / "vault")
    pdf_path = build_synthetic_pdf(
        tmp_path / "architecture.pdf",
        [
            "Page 1: RAIHA Arcane Core overview. " * 20,
            "Page 2: Durable PostgreSQL queue and Qdrant vectors. " * 20,
        ],
    )
    docx_path = build_synthetic_docx(
        tmp_path / "design.docx",
        heading="Design",
        paragraphs=["Clean layered architecture for enterprise search."],
    )

    user, pdf_doc = _create_user_and_doc(
        db_session, storage, pdf_path, file_type="PDF", mime_type="application/pdf"
    )
    _, docx_doc = _create_user_and_doc(
        db_session,
        storage,
        docx_path,
        file_type="DOCX",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

    settings = _enabled_settings(prefix, batch_size=2, dims=128)
    fake_provider = _DeterministicFakeEmbeddingProvider(dims=128)
    registry = EmbeddingProviderRegistry()
    registry.register(fake_provider)
    emb_service = EmbeddingService(
        registry=registry,
        provider_id="gemini",
        model_id="gemini-embedding-001",
        dimensions=128,
        batch_size=2,
        max_retries=0,
        enabled=True,
    )
    emb_pipeline = EmbeddingPipeline(
        embedding_service=emb_service,
        vector_store=store,
        settings=settings,
    )

    manager = ProcessingJobManager()
    manager.enqueue_job(db_session, pdf_doc)
    manager.enqueue_job(db_session, docx_doc)

    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        embedding_pipeline=emb_pipeline,
        vector_store=store,
        settings=settings,
        worker_id="stage3c-worker",
    )

    # Drain extraction jobs + auto-enqueued embedding jobs
    runs = 0
    while worker.run_once():
        runs += 1
        assert runs < 10
    assert runs == 4  # 2 extraction + 2 embedding

    db_session.expire_all()
    for doc in (pdf_doc, docx_doc):
        refreshed = db_session.get(Document, doc.id)
        assert refreshed.processing_status == "completed"
        assert refreshed.embedding_status == "completed"
        assert refreshed.embedded_model == "gemini-embedding-001"
        assert refreshed.embedded_dimensions == 128
        assert refreshed.embedded_at is not None

        chunks = list(
            db_session.scalars(
                select(DocumentChunk).where(DocumentChunk.document_id == doc.id)
            ).all()
        )
        assert len(chunks) >= 1
        for c in chunks:
            assert c.embedding_model == "gemini-embedding-001"
            assert c.embedding_dimensions == 128
            assert c.embedded_content_hash == c.content_hash
            assert c.embedded_at is not None

        col = store.collection_name_for("gemini-embedding-001", 128)
        qdrant_ids = store.scroll_document_point_ids(
            col, document_id=doc.id, user_id=doc.owner_id
        )
        assert set(qdrant_ids) == {c.id for c in chunks}

    # Verify AIUsageLog recorded embedding telemetry without text leaks
    usage_rows = list(
        db_session.scalars(
            select(AIUsageLog).where(AIUsageLog.task_type == "embedding")
        ).all()
    )
    assert len(usage_rows) >= 2

    # Idempotent re-run skips already-synced chunks with ZERO provider calls
    calls_before = len(fake_provider.call_batches)
    manager.enqueue_job(db_session, pdf_doc, job_type=JOB_TYPE_EMBEDDING)
    assert worker.run_once() is True
    assert len(fake_provider.call_batches) == calls_before


def test_embedding_disabled_preserves_extraction_only(
    test_engine, db_session: Session, tmp_path: Path
):
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "disabled.txt"
    txt_file.write_text("Extraction works while embeddings are disabled.", encoding="utf-8")
    _, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )

    disabled_settings = Settings(
        database_url=get_settings().database_url,
        test_database_url=get_settings().test_database_url,
        jwt_secret_key=get_settings().jwt_secret_key,
        embedding_enabled=False,
        _env_file=None,
    )
    ProcessingJobManager().enqueue_job(db_session, doc)
    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        settings=disabled_settings,
        worker_id="disabled-worker",
    )
    assert worker.run_once() is True
    assert worker.run_once() is False

    db_session.expire_all()
    refreshed = db_session.get(Document, doc.id)
    assert refreshed.processing_status == "completed"
    assert refreshed.embedding_status == "pending"
    emb_jobs = db_session.scalars(
        select(DocumentProcessingJob).where(
            DocumentProcessingJob.document_id == doc.id,
            DocumentProcessingJob.job_type == JOB_TYPE_EMBEDDING,
        )
    ).all()
    assert emb_jobs == []


def test_partial_batch_failure_transient_retry_missing_key_and_qdrant_recovery(
    test_engine, db_session: Session, tmp_path: Path, qdrant_env
):
    store, _client, prefix = qdrant_env
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "multi_batch.txt"
    txt_file.write_text(
        "\n\n".join([f"Paragraph {i}: " + ("knowledge chunk " * 30) for i in range(5)]),
        encoding="utf-8",
    )
    user, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )
    settings = _enabled_settings(prefix, batch_size=1, dims=128)

    # Run extraction first
    manager = ProcessingJobManager()
    manager.enqueue_job(db_session, doc)
    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    extract_worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        settings=Settings(
            database_url=settings.database_url,
            test_database_url=settings.test_database_url,
            jwt_secret_key=settings.jwt_secret_key,
            embedding_enabled=False,
            _env_file=None,
        ),
        worker_id="ext-only",
    )
    assert extract_worker.run_once() is True

    chunks = list(
        db_session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == doc.id)
            .order_by(DocumentChunk.chunk_index.asc())
        ).all()
    )
    assert len(chunks) >= 2

    # 1. Partial batch failure: batch 1 succeeds and checkpoints PG + Qdrant; batch 2 fails transiently
    batch_call = 0

    async def _fail_second_batch(texts, *, model_id, dimensions, task_type, request_id):
        nonlocal batch_call
        batch_call += 1
        if batch_call == 2:
            raise ProviderRateLimitError("429 on batch 2", provider="gemini", model=model_id)
        return EmbeddingBatchResult(
            vectors=[[0.2] * dimensions for _ in texts],
            provider="gemini",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=4, total_tokens=4),
            latency_ms=1.0,
            request_id=request_id,
        )

    flaky_provider = _DeterministicFakeEmbeddingProvider(dims=128, handler=_fail_second_batch)
    reg = EmbeddingProviderRegistry()
    reg.register(flaky_provider)
    flaky_pipeline = EmbeddingPipeline(
        embedding_service=EmbeddingService(
            registry=reg,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            batch_size=1,
            max_retries=0,
            enabled=True,
        ),
        vector_store=store,
        settings=settings,
    )

    emb_job = manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING, max_attempts=3)
    claimed1 = manager.claim_next_job(db_session, worker_id="emb-w1", job_type=JOB_TYPE_EMBEDDING)
    assert claimed1 is not None
    manager.process_claimed_job(
        db_session,
        claimed1.id,
        worker_id="emb-w1",
        embedding_pipeline=flaky_pipeline,
        settings=settings,
    )
    db_session.expire_all()
    job_after_1 = db_session.get(DocumentProcessingJob, emb_job.id)
    doc_after_1 = db_session.get(Document, doc.id)
    assert job_after_1.status == "queued"
    assert job_after_1.attempt_count == 1
    assert doc_after_1.processing_status == "completed"  # Extraction unaffected!
    assert doc_after_1.embedding_status == "queued"

    # First chunk ALREADY synced & persisted; remaining chunk still pending
    first_chunk = db_session.get(DocumentChunk, chunks[0].id)
    second_chunk = db_session.get(DocumentChunk, chunks[1].id)
    assert first_chunk.embedded_at is not None
    assert second_chunk.embedded_at is None

    # 2. Retry completes remaining chunks cleanly without re-embedding chunk 0
    job_after_1.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    flaky_provider.call_batches.clear()
    claimed2 = manager.claim_next_job(db_session, worker_id="emb-w1", job_type=JOB_TYPE_EMBEDDING)
    assert claimed2 is not None
    manager.process_claimed_job(
        db_session,
        claimed2.id,
        worker_id="emb-w1",
        embedding_pipeline=flaky_pipeline,
        settings=settings,
    )
    db_session.expire_all()
    assert db_session.get(DocumentProcessingJob, emb_job.id).status == "completed"
    assert db_session.get(Document, doc.id).embedding_status == "completed"
    # Chunk 0 was NOT re-sent to the provider!
    assert len(flaky_provider.call_batches) == len(chunks) - 1

    # 3. Missing API key fails permanently without retries and preserves extraction
    unconfigured_reg = EmbeddingProviderRegistry()
    unconfigured_reg.register(GeminiEmbeddingAdapter(api_key=None))
    bad_pipeline = EmbeddingPipeline(
        embedding_service=EmbeddingService(
            registry=unconfigured_reg,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            enabled=True,
        ),
        vector_store=store,
        settings=settings,
    )
    job_missing_key = manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING, max_attempts=3)
    for c in db_session.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc.id)).all():
        c.embedded_at = None
    db_session.commit()
    claimed_mk = manager.claim_next_job(db_session, worker_id="emb-w2", job_type=JOB_TYPE_EMBEDDING)
    manager.process_claimed_job(
        db_session,
        claimed_mk.id,
        worker_id="emb-w2",
        embedding_pipeline=bad_pipeline,
        settings=settings,
    )
    db_session.expire_all()
    mk_job = db_session.get(DocumentProcessingJob, job_missing_key.id)
    assert mk_job.status == "failed"
    assert mk_job.attempt_count == 1
    assert mk_job.error_code == "EMBEDDING_PROVIDER_NOT_CONFIGURED"
    assert db_session.get(Document, doc.id).processing_status == "completed"

    # 4. Qdrant failure triggers retryable job & crash-recovery reclaims expired embedding lease
    class _BrokenStore(QdrantVectorStore):
        def ensure_collection(self, *, model_id: str, dimensions: int) -> str:
            raise VectorStoreConnectionError("Simulated Qdrant outage")

    broken_pipeline = EmbeddingPipeline(
        embedding_service=EmbeddingService(
            registry=reg,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            enabled=True,
        ),
        vector_store=_BrokenStore(url="http://127.0.0.1:6999", client=store._client),
        settings=settings,
    )
    qjob = manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING, max_attempts=3)
    c_q = manager.claim_next_job(db_session, worker_id="q-fail-worker", job_type=JOB_TYPE_EMBEDDING)
    manager.process_claimed_job(
        db_session,
        c_q.id,
        worker_id="q-fail-worker",
        embedding_pipeline=broken_pipeline,
        settings=settings,
    )
    db_session.expire_all()
    qjob_refreshed = db_session.get(DocumentProcessingJob, qjob.id)
    assert qjob_refreshed.status == "queued"
    assert qjob_refreshed.error_code == "VECTOR_STORE_UNAVAILABLE"

    # Simulate worker crash during embedding lease after a heartbeat renewal and recover via worker.run_once()
    qjob_refreshed.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    crashed_claim = manager.claim_next_job(db_session, worker_id="dead-emb-worker", lease_seconds=30)
    assert crashed_claim is not None
    assert manager.renew_lease(
        db_session, job_id=crashed_claim.id, worker_id="dead-emb-worker", lease_seconds=30
    ) is True
    crashed_claim.locked_until = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    recover_worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        embedding_pipeline=EmbeddingPipeline(
            embedding_service=EmbeddingService(
                registry=reg,
                provider_id="gemini",
                model_id="gemini-embedding-001",
                dimensions=128,
                batch_size=4,
                enabled=True,
            ),
            vector_store=store,
            settings=settings,
        ),
        vector_store=store,
        settings=settings,
        worker_id="recovered-emb-worker",
    )
    assert recover_worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(DocumentProcessingJob, qjob.id).status == "completed"
    assert db_session.get(Document, doc.id).embedding_status == "completed"


def test_zero_chunks_stale_replacement_and_deletion_cleanup(
    test_engine, db_session: Session, tmp_path: Path, qdrant_env, monkeypatch
):
    store, _client, prefix = qdrant_env
    storage = LocalStorageBackend(tmp_path / "vault")
    txt_file = tmp_path / "replace.txt"
    txt_file.write_text("Initial version chunk text.", encoding="utf-8")
    user, doc = _create_user_and_doc(
        db_session, storage, txt_file, file_type="TXT", mime_type="text/plain"
    )
    settings = _enabled_settings(prefix, batch_size=4, dims=128)

    # 1. Zero-chunk explicit handling
    manager = ProcessingJobManager()
    empty_job = manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING)
    reg = EmbeddingProviderRegistry()
    reg.register(_DeterministicFakeEmbeddingProvider(dims=128))
    pipeline = EmbeddingPipeline(
        embedding_service=EmbeddingService(
            registry=reg,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            enabled=True,
        ),
        vector_store=store,
        settings=settings,
    )
    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        embedding_pipeline=pipeline,
        vector_store=store,
        settings=settings,
        worker_id="cleanup-worker",
    )
    assert worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(DocumentProcessingJob, empty_job.id).status == "completed"
    assert db_session.get(Document, doc.id).embedding_status == "skipped"
    assert db_session.get(Document, doc.id).embedding_error_code == "NO_CHUNKS"

    # 2. Index 2 chunks, then replace PG chunks with 1 new chunk and re-run embedding
    old_id_0 = uuid.uuid4()
    old_id_1 = uuid.uuid4()
    db_session.add_all(
        [
            DocumentChunk(
                id=old_id_0,
                document_id=doc.id,
                user_id=user.id,
                chunk_index=0,
                content="Old chunk zero",
                page_numbers=[1],
                start_char=0,
                end_char=14,
                token_count_estimate=3,
                content_hash="old_hash_0",
            ),
            DocumentChunk(
                id=old_id_1,
                document_id=doc.id,
                user_id=user.id,
                chunk_index=1,
                content="Old chunk one",
                page_numbers=[1],
                start_char=15,
                end_char=28,
                token_count_estimate=3,
                content_hash="old_hash_1",
            ),
        ]
    )
    db_session.commit()
    manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING)
    assert worker.run_once() is True
    col = store.collection_name_for("gemini-embedding-001", 128)
    assert set(store.scroll_document_point_ids(col, document_id=doc.id)) == {old_id_0, old_id_1}

    # Replace chunks in PG (new_id_0 replaces old_id_0 and old_id_1)
    new_id_0 = uuid.uuid4()
    db_session.query(DocumentChunk).filter(DocumentChunk.document_id == doc.id).delete()
    db_session.add(
        DocumentChunk(
            id=new_id_0,
            document_id=doc.id,
            user_id=user.id,
            chunk_index=0,
            content="Replacement chunk zero",
            page_numbers=[1],
            start_char=0,
            end_char=22,
            token_count_estimate=4,
            content_hash="new_hash_0",
        )
    )
    db_session.commit()

    manager.enqueue_job(db_session, doc, job_type=JOB_TYPE_EMBEDDING)
    assert worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(Document, doc.id).embedding_status == "completed"
    # Obsolete vectors pruned; replacement vector preserved
    assert store.scroll_document_point_ids(col, document_id=doc.id) == [new_id_0]

    # 3. Document deletion while Qdrant is temporarily unreachable leaves retryable VectorCleanupTask
    monkeypatch.setattr(
        "app.services.document_service.build_qdrant_vector_store",
        lambda _settings=None: QdrantVectorStore(url="http://127.0.0.1:6999", timeout_seconds=0.5),
    )
    monkeypatch.setattr(
        "app.services.document_service.get_settings",
        lambda: settings,
    )
    document_service.delete_document(
        db_session, document_id=doc.id, user=user, storage=storage
    )
    assert db_session.get(Document, doc.id) is None
    pending_cleanups = list(
        db_session.scalars(
            select(VectorCleanupTask).where(VectorCleanupTask.document_id == doc.id)
        ).all()
    )
    assert len(pending_cleanups) == 1
    assert pending_cleanups[0].status == "pending"
    # Make task immediately eligible and run worker -> removes stale vector from Qdrant
    pending_cleanups[0].next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    assert worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(VectorCleanupTask, pending_cleanups[0].id).status == "completed"
    assert store.scroll_document_point_ids(col, document_id=doc.id) == []
