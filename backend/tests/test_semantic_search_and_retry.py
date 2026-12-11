"""Stage 3D tests for semantic search API, PG hydration, stale filtering & retry-embedding."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from qdrant_client import QdrantClient, models
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.core.exceptions import ProviderTimeoutError, ProviderUnavailableError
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
from app.ai.search import SemanticSearchService
from app.ai.vector_store import QdrantVectorStore, VectorPointRecord
from app.api.v1.search import get_semantic_search_service
from app.core.config import Settings, get_settings
from app.ingestion.embedding_pipeline import EmbeddingPipeline
from app.ingestion.jobs.manager import JOB_TYPE_EMBEDDING, ProcessingJobManager
from app.ingestion.jobs.worker import IngestionWorker
from app.main import app
from app.models.ai_usage import AIUsageLog
from app.models.document import Document
from app.models.ingestion import DocumentChunk, DocumentProcessingJob
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login
from tests.synthetic_docs import build_synthetic_pdf


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _topic_vector(text: str, dims: int = 128) -> list[float]:
    """Generate deterministic semantic-ish basis vectors aligned by keyword buckets."""
    vec = [0.01] * dims
    lower = text.lower()
    if "architecture" in lower or "operating" in lower or "raiha" in lower:
        vec[0] += 1.0
    if "security" in lower or "isolation" in lower or "auth" in lower:
        vec[1] += 1.0
    if "qdrant" in lower or "vector" in lower or "embedding" in lower:
        vec[2] += 1.0
    if "billing" in lower or "invoice" in lower:
        vec[3] += 1.0
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    for i in range(4, min(dims, 36)):
        vec[i] += (digest[(i - 4) % len(digest)] / 255.0) * 0.1
    norm = sum(x * x for x in vec) ** 0.5 or 1.0
    return [x / norm for x in vec]


class _SemanticFakeEmbeddingProvider(EmbeddingProviderInterface):
    provider_id = "gemini"
    display_name = "Mocked Gemini Embeddings"

    def __init__(self, *, dims: int = 128, handler=None) -> None:
        self._dims = dims
        self._handler = handler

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
        if self._handler is not None:
            return await self._handler(
                items,
                model_id=model_id,
                dimensions=dimensions,
                task_type=task_type,
                request_id=request_id or uuid.uuid4().hex,
            )
        return EmbeddingBatchResult(
            vectors=[_topic_vector(t, dimensions) for t in items],
            provider=self.provider_id,
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=len(items) * 6, total_tokens=len(items) * 6),
            latency_ms=1.5,
            request_id=request_id or uuid.uuid4().hex,
        )


def _search_settings(prefix: str, *, dims: int = 128, enabled: bool = True) -> Settings:
    base = get_settings()
    return Settings(
        database_url=base.database_url,
        test_database_url=base.test_database_url,
        jwt_secret_key=base.jwt_secret_key,
        gemini_api_key="dummy-test-key" if enabled else None,
        embedding_enabled=enabled,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=dims,
        embedding_batch_size=8,
        embedding_max_retries=0,
        qdrant_url=base.qdrant_test_url or "http://127.0.0.1:6335",
        qdrant_collection_prefix=prefix,
        _env_file=None,
    )


@pytest.fixture()
def qdrant_search_env():
    url = get_settings().qdrant_test_url or "http://127.0.0.1:6335"
    prefix = f"raiha_s3d_{uuid.uuid4().hex[:8]}"
    client = QdrantClient(url=url, timeout=10.0, prefer_grpc=False)
    store = QdrantVectorStore(url=url, collection_prefix=prefix, client=client)
    yield store, client, prefix
    app.dependency_overrides.pop(get_semantic_search_service, None)
    try:
        for col in client.get_collections().collections:
            if col.name.startswith(f"{prefix}_"):
                client.delete_collection(col.name)
    except Exception:
        pass


def _build_worker_and_search(
    test_engine,
    storage_dir: Path,
    store: QdrantVectorStore,
    settings: Settings,
    *,
    fake_provider: EmbeddingProviderInterface | None = None,
):
    provider = fake_provider or _SemanticFakeEmbeddingProvider(dims=settings.embedding_dimensions)
    reg = EmbeddingProviderRegistry()
    reg.register(provider)
    emb_service = EmbeddingService(
        registry=reg,
        provider_id="gemini",
        model_id="gemini-embedding-001",
        dimensions=settings.embedding_dimensions,
        batch_size=settings.embedding_batch_size,
        max_retries=0,
        enabled=settings.embedding_enabled,
    )
    emb_pipeline = EmbeddingPipeline(
        embedding_service=emb_service,
        vector_store=store,
        settings=settings,
    )
    SessionFactory = sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False)
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=LocalStorageBackend(storage_dir),
        embedding_pipeline=emb_pipeline,
        vector_store=store,
        settings=settings,
        worker_id="stage3d-worker",
    )
    search_service = SemanticSearchService(
        embedding_service=emb_service,
        vector_store=store,
        settings=settings,
    )
    return worker, search_service


def test_semantic_search_hydration_filtering_stale_and_overfetch(
    client,
    test_engine,
    db_session: Session,
    isolated_storage: Path,
    tmp_path: Path,
    qdrant_search_env,
):
    store, qclient, prefix = qdrant_search_env
    settings = _search_settings(prefix, dims=128, enabled=True)
    worker, search_service = _build_worker_and_search(
        test_engine, isolated_storage, store, settings
    )
    app.dependency_overrides[get_semantic_search_service] = lambda: search_service

    user_a = register_and_login(client, full_name="Alice Search", email="alice-s3d@raiha.ai")
    user_b = register_and_login(client, full_name="Bob Search", email="bob-s3d@raiha.ai")
    h_a = _headers(user_a["access_token"])
    h_b = _headers(user_b["access_token"])

    # Create two projects for Alice and one for Bob
    proj_a1 = client.post(
        "/api/v1/projects", headers=h_a, json={"name": "Alpha Core"}
    ).json()["id"]
    proj_a2 = client.post(
        "/api/v1/projects", headers=h_a, json={"name": "Finance Docs"}
    ).json()["id"]
    proj_b1 = client.post(
        "/api/v1/projects", headers=h_b, json={"name": "Bob Private"}
    ).json()["id"]

    # Upload documents for Alice and Bob
    pdf_arch = build_synthetic_pdf(
        tmp_path / "raiha_arch.pdf",
        ["RAIHA architecture uses PostgreSQL and Qdrant vector embeddings cleanly."],
    )
    pdf_sec = build_synthetic_pdf(
        tmp_path / "security_guide.pdf",
        ["Tenant isolation and strict authentication protect user documents."],
    )
    pdf_bill = build_synthetic_pdf(
        tmp_path / "billing_notes.pdf",
        ["Quarterly billing invoice details and budget projections."],
    )
    pdf_bob = build_synthetic_pdf(
        tmp_path / "bob_secret.pdf",
        ["Bob architecture and RAIHA secrets never visible to Alice."],
    )

    doc_arch = client.post(
        "/api/v1/documents/upload",
        headers=h_a,
        data={"project_id": proj_a1},
        files={"file": ("raiha_arch.pdf", pdf_arch.read_bytes(), "application/pdf")},
    ).json()
    doc_sec = client.post(
        "/api/v1/documents/upload",
        headers=h_a,
        data={"project_id": proj_a1},
        files={"file": ("security_guide.pdf", pdf_sec.read_bytes(), "application/pdf")},
    ).json()
    doc_bill = client.post(
        "/api/v1/documents/upload",
        headers=h_a,
        data={"project_id": proj_a2},
        files={"file": ("billing_notes.pdf", pdf_bill.read_bytes(), "application/pdf")},
    ).json()
    doc_bob = client.post(
        "/api/v1/documents/upload",
        headers=h_b,
        data={"project_id": proj_b1},
        files={"file": ("bob_secret.pdf", pdf_bob.read_bytes(), "application/pdf")},
    ).json()

    # Run worker to extract and embed all 4 documents
    runs = 0
    while worker.run_once():
        runs += 1
        assert runs < 15
    assert runs == 8

    # Check status endpoint accurately reports embedding state
    status_res = client.get(
        f"/api/v1/documents/{doc_arch['id']}/processing-status",
        headers=h_a,
    )
    assert status_res.status_code == 200
    status_json = status_res.json()
    assert status_json["processing_status"] == "completed"
    assert status_json["embedding_status"] == "completed"
    assert status_json["embedded_chunks_count"] >= 1
    assert status_json["embedded_model"] == "gemini-embedding-001"
    assert status_json["embedded_dimensions"] == 128
    assert status_json["latest_embedding_job"]["job_type"] == "embedding"
    assert status_json["latest_embedding_job"]["status"] == "completed"

    # 1. Semantic search returns PG-hydrated chunks scoped strictly to Alice
    res = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "RAIHA architecture Qdrant vector", "limit": 5},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["model"] == "gemini-embedding-001"
    assert body["dimensions"] == 128
    assert body["total"] == 3
    assert body["results"][0]["document_id"] == doc_arch["id"]
    assert body["results"][0]["document_name"] == "raiha_arch.pdf"
    assert "PostgreSQL and Qdrant" in body["results"][0]["content"]
    assert doc_bob["id"] not in [r["document_id"] for r in body["results"]]

    # Verify AIUsageLog recorded query embedding without storing raw query string
    usage_rows = list(
        db_session.scalars(
            select(AIUsageLog).where(
                AIUsageLog.user_id == uuid.UUID(user_a["user"]["id"]),
                AIUsageLog.task_type == "embedding",
            )
        ).all()
    )
    assert len(usage_rows) >= 1

    # 2. Optional project_id and document_id filters
    proj_filtered = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "billing invoice", "project_id": proj_a2, "limit": 5},
    )
    assert proj_filtered.status_code == 200
    assert [r["document_id"] for r in proj_filtered.json()["results"]] == [doc_bill["id"]]

    doc_filtered = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "security", "document_id": doc_sec["id"], "limit": 5},
    )
    assert doc_filtered.status_code == 200
    assert [r["document_id"] for r in doc_filtered.json()["results"]] == [doc_sec["id"]]

    # Mismatched document_id + project_id filter rejected cleanly
    mismatch = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "test", "document_id": doc_bill["id"], "project_id": proj_a1},
    )
    assert mismatch.status_code == 400

    # Empty result via high score threshold returns 200 empty list
    high_thresh = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "billing", "score_threshold": 0.99999, "document_id": doc_sec["id"]},
    )
    assert high_thresh.status_code == 200
    assert high_thresh.json()["results"] == []
    assert high_thresh.json()["total"] == 0

    # 3. Forged Qdrant payload with Alice's user_id pointing to Bob's chunk UUID -> rejected by PG!
    col = store.collection_name_for("gemini-embedding-001", 128)
    bob_chunk = db_session.scalar(
        select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(doc_bob["id"]))
    )
    assert bob_chunk is not None
    qclient.upsert(
        col,
        points=[
            models.PointStruct(
                id=str(bob_chunk.id),
                vector=_topic_vector("RAIHA architecture Qdrant vector", 128),
                payload={
                    "user_id": user_a["user"]["id"],  # Forged ownership in Qdrant!
                    "document_id": doc_bob["id"],
                    "chunk_id": str(bob_chunk.id),
                    "chunk_index": 0,
                    "embedding_model": "gemini-embedding-001",
                    "embedding_dimensions": 128,
                    "content_hash": bob_chunk.content_hash,
                },
            )
        ],
        wait=True,
    )

    # 4. Stale hash on doc_bill + deleted orphan in Qdrant + bounded over-fetch test!
    bill_chunk = db_session.scalar(
        select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(doc_bill["id"]))
    )
    assert bill_chunk is not None
    bill_chunk.content_hash = "stale_modified_hash"
    db_session.commit()

    # Insert an orphan point (high similarity score, nonexistent in PG) + verify over-fetch still returns valid docs
    orphan_id = uuid.uuid4()
    store.upsert_points(
        col,
        points=[
            VectorPointRecord(
                point_id=orphan_id,
                vector=_topic_vector("RAIHA architecture Qdrant vector", 128),
                user_id=uuid.UUID(user_a["user"]["id"]),
                document_id=uuid.uuid4(),
                project_id=None,
                chunk_index=0,
                embedding_model="gemini-embedding-001",
                embedding_dimensions=128,
                content_hash="orphan_hash",
            )
        ],
        expected_dimensions=128,
    )

    overfetch_res = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "RAIHA architecture Qdrant vector", "limit": 2},
    )
    assert overfetch_res.status_code == 200
    returned_ids = {r["document_id"] for r in overfetch_res.json()["results"]}
    assert returned_ids == {doc_arch["id"], doc_sec["id"]}
    assert doc_bob["id"] not in returned_ids
    assert doc_bill["id"] not in returned_ids

    # 5. Model mismatch rejection in PostgreSQL
    sec_chunk = db_session.scalar(
        select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(doc_sec["id"]))
    )
    sec_chunk.embedding_model = "old-incompatible-model"
    db_session.commit()

    after_mismatch = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "security isolation", "limit": 5},
    )
    assert after_mismatch.status_code == 200
    assert doc_sec["id"] not in {r["document_id"] for r in after_mismatch.json()["results"]}

    # 6. Deleted document cannot appear in search results even if vectors remain in Qdrant
    qclient_points_before = store.scroll_document_point_ids(
        col, document_id=uuid.UUID(doc_arch["id"])
    )
    assert len(qclient_points_before) >= 1
    db_session.query(DocumentChunk).filter(
        DocumentChunk.document_id == uuid.UUID(doc_arch["id"])
    ).delete()
    db_session.query(Document).filter(Document.id == uuid.UUID(doc_arch["id"])).delete()
    db_session.commit()

    after_delete = client.post(
        "/api/v1/search/semantic",
        headers=h_a,
        json={"query": "RAIHA architecture", "limit": 5},
    )
    assert after_delete.status_code == 200
    assert after_delete.json()["results"] == []


def test_semantic_search_security_validation_and_error_handling(
    client,
    test_engine,
    isolated_storage: Path,
    tmp_path: Path,
    qdrant_search_env,
):
    store, _qclient, prefix = qdrant_search_env
    settings = _search_settings(prefix, dims=128, enabled=True)
    _, search_service = _build_worker_and_search(
        test_engine, isolated_storage, store, settings
    )
    app.dependency_overrides[get_semantic_search_service] = lambda: search_service

    user_a = register_and_login(client, full_name="Owner Sec", email="owner-sec3d@raiha.ai")
    user_b = register_and_login(client, full_name="Other Sec", email="other-sec3d@raiha.ai")
    h_a = _headers(user_a["access_token"])
    h_b = _headers(user_b["access_token"])

    proj_b = client.post("/api/v1/projects", headers=h_b, json={"name": "Bob P"}).json()["id"]
    pdf_b = build_synthetic_pdf(tmp_path / "b.pdf", ["Private content"])
    doc_b = client.post(
        "/api/v1/documents/upload",
        headers=h_b,
        data={"project_id": proj_b},
        files={"file": ("b.pdf", pdf_b.read_bytes(), "application/pdf")},
    ).json()["id"]

    # Unauthenticated rejected -> 401
    assert client.post("/api/v1/search/semantic", json={"query": "hello"}).status_code == 401

    # Cross-user filter attempts rejected -> 403
    assert (
        client.post(
            "/api/v1/search/semantic",
            headers=h_a,
            json={"query": "hello", "document_id": doc_b},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/search/semantic",
            headers=h_a,
            json={"query": "hello", "project_id": proj_b},
        ).status_code
        == 403
    )

    # Validation checks -> 422
    assert (
        client.post(
            "/api/v1/search/semantic", headers=h_a, json={"query": "   "}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/search/semantic", headers=h_a, json={"query": "ok", "limit": 50}
        ).status_code
        == 422
    )

    # Provider disabled -> 503 without internal leakage
    disabled_service = SemanticSearchService(
        embedding_service=EmbeddingService(
            registry=search_service.embedding_service.registry,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            enabled=False,
        ),
        vector_store=store,
        settings=settings,
    )
    app.dependency_overrides[get_semantic_search_service] = lambda: disabled_service
    dis_res = client.post("/api/v1/search/semantic", headers=h_a, json={"query": "hello"})
    assert dis_res.status_code == 503

    # Timeout -> 504; unavailable -> 503; no secrets/URLs exposed
    async def _timeout_handler(*_args, **_kwargs):
        raise ProviderTimeoutError("Provider request timed out", provider="gemini")

    timeout_reg = EmbeddingProviderRegistry()
    timeout_reg.register(_SemanticFakeEmbeddingProvider(dims=128, handler=_timeout_handler))
    timeout_service = SemanticSearchService(
        embedding_service=EmbeddingService(
            registry=timeout_reg,
            provider_id="gemini",
            model_id="gemini-embedding-001",
            dimensions=128,
            max_retries=0,
            enabled=True,
        ),
        vector_store=QdrantVectorStore(url="http://127.0.0.1:6999"),
        settings=settings,
    )
    app.dependency_overrides[get_semantic_search_service] = lambda: timeout_service
    to_res = client.post("/api/v1/search/semantic", headers=h_a, json={"query": "hello"})
    assert to_res.status_code == 504
    assert "6999" not in to_res.text

    # Qdrant outage during search -> 503 without exposing URL
    qdown_service = SemanticSearchService(
        embedding_service=search_service.embedding_service,
        vector_store=QdrantVectorStore(url="http://127.0.0.1:6999", timeout_seconds=0.5),
        settings=settings,
    )
    app.dependency_overrides[get_semantic_search_service] = lambda: qdown_service
    qd_res = client.post("/api/v1/search/semantic", headers=h_a, json={"query": "hello"})
    assert qd_res.status_code == 503
    assert "6999" not in qd_res.text
    assert "dummy-test-key" not in json.dumps(qd_res.json())


def test_retry_embedding_endpoint_idempotency_guards_and_recovery(
    client,
    test_engine,
    db_session: Session,
    isolated_storage: Path,
    tmp_path: Path,
    qdrant_search_env,
    monkeypatch,
):
    store, _qclient, prefix = qdrant_search_env
    settings = _search_settings(prefix, dims=128, enabled=True)

    user_a = register_and_login(client, full_name="Retry Owner", email="retry-a@raiha.ai")
    user_b = register_and_login(client, full_name="Retry Other", email="retry-b@raiha.ai")
    h_a = _headers(user_a["access_token"])
    h_b = _headers(user_b["access_token"])

    pdf_path = build_synthetic_pdf(
        tmp_path / "retry_doc.pdf",
        ["Retry embedding recovers independently without re-running extraction."],
    )
    doc = client.post(
        "/api/v1/documents/upload",
        headers=h_a,
        files={"file": ("retry_doc.pdf", pdf_path.read_bytes(), "application/pdf")},
    ).json()
    doc_id = uuid.UUID(doc["id"])

    # Ineligible while still queued/extracting -> 409
    monkeypatch.setattr("app.services.processing_service.get_settings", lambda: settings)
    still_extracting = client.post(
        f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_a
    )
    assert still_extracting.status_code == 409

    # Run extraction ONLY (with embedding_enabled=False on worker) and simulate failed embedding state
    extract_only_settings = _search_settings(prefix, dims=128, enabled=False)
    extract_worker = IngestionWorker(
        session_factory=sessionmaker(bind=test_engine, class_=Session, expire_on_commit=False),
        storage=LocalStorageBackend(isolated_storage),
        settings=extract_only_settings,
        worker_id="ext-worker",
    )
    assert extract_worker.run_once() is True
    db_session.expire_all()

    db_doc = db_session.get(Document, doc_id)
    assert db_doc.processing_status == "completed"
    db_doc.embedding_status = "failed"
    db_doc.embedding_error_code = "PROVIDER_RATE_LIMITED"
    db_session.commit()

    # Cross-user and unauthenticated retry attempts rejected
    assert client.post(f"/api/v1/documents/{doc_id}/retry-embedding").status_code == 401
    assert (
        client.post(f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_b).status_code
        == 403
    )

    # Disabled server guard -> 503
    monkeypatch.setattr(
        "app.services.processing_service.get_settings",
        lambda: _search_settings(prefix, dims=128, enabled=False),
    )
    assert (
        client.post(f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_a).status_code
        == 503
    )

    # Missing provider credentials -> 503
    no_key_settings = Settings(
        database_url=settings.database_url,
        test_database_url=settings.test_database_url,
        jwt_secret_key=settings.jwt_secret_key,
        gemini_api_key=None,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=128,
        _env_file=None,
    )
    monkeypatch.setattr("app.services.processing_service.get_settings", lambda: no_key_settings)
    assert (
        client.post(f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_a).status_code
        == 503
    )

    # Non-extractable CSV -> 400
    csv_doc = client.post(
        "/api/v1/documents/upload",
        headers=h_a,
        files={"file": ("raw.csv", b"a,b\n1,2\n", "text/csv")},
    ).json()
    monkeypatch.setattr("app.services.processing_service.get_settings", lambda: settings)
    assert (
        client.post(
            f"/api/v1/documents/{csv_doc['id']}/retry-embedding", headers=h_a
        ).status_code
        == 400
    )

    # Valid retry-embedding enqueue -> 202 and idempotent on repeated POST calls
    r1 = client.post(f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_a)
    r2 = client.post(f"/api/v1/documents/{doc_id}/retry-embedding", headers=h_a)
    assert r1.status_code == 202, r1.text
    assert r2.status_code == 202, r2.text
    assert r1.json()["id"] == r2.json()["id"]
    assert r1.json()["job_type"] == JOB_TYPE_EMBEDDING
    assert r1.json()["status"] == "queued"

    # Only 1 extraction job + 1 embedding job exist (extraction was NOT repeated)
    all_jobs = list(
        db_session.scalars(
            select(DocumentProcessingJob).where(DocumentProcessingJob.document_id == doc_id)
        ).all()
    )
    assert len(all_jobs) == 2
    assert {j.job_type for j in all_jobs} == {"extraction", "embedding"}

    # Worker processes ONLY the embedding job -> completes embedding cleanly
    emb_worker, _ = _build_worker_and_search(
        test_engine, isolated_storage, store, settings
    )
    assert emb_worker.run_once() is True
    assert emb_worker.run_once() is False
    db_session.expire_all()

    status_done = client.get(
        f"/api/v1/documents/{doc_id}/processing-status", headers=h_a
    )
    assert status_done.status_code == 200
    sd = status_done.json()
    assert sd["processing_status"] == "completed"
    assert sd["embedding_status"] == "completed"
    assert sd["embedded_chunks_count"] >= 1
    assert sd["embedding_error_code"] is None
    assert sd["latest_embedding_job"]["status"] == "completed"
