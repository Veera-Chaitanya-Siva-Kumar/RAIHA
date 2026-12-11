"""Tests for Stage 1-6 document processing visibility, worker reliability & lifecycle."""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from pathlib import Path

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.core.capabilities import AICapability
from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import ModelRegistry, ProviderRegistry, build_default_models
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter
from app.ai.embeddings import (
    EmbeddingBatchResult,
    EmbeddingModelSpec,
    EmbeddingProviderInterface,
    EmbeddingProviderRegistry,
    EmbeddingService,
    EmbeddingTaskType,
    EmbeddingUsage,
)
from app.ai.providers.base import BaseLLMProvider
from app.ai.rag import RAGService, SemanticRetriever
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, AIUsageMetrics
from app.ai.search import SemanticSearchService
from app.ai.vector_store import QdrantVectorStore
from app.api.v1.rag import get_rag_service
from app.api.v1.search import get_semantic_search_service
from app.core.config import Settings, get_settings
from app.ingestion.embedding_pipeline import EmbeddingPipeline
from app.ingestion.jobs.worker import IngestionWorker
from app.main import app
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login
from tests.synthetic_docs import build_image_only_pdf, build_synthetic_pdf


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _deterministic_vec(text: str, dims: int = 128) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    vec = [0.05 + (digest[i % len(digest)] / 255.0) * 0.2 for i in range(dims)]
    if "architecture" in text.lower() or "postgresql" in text.lower():
        vec[0] += 1.0
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


class _FakeEmbedProvider(EmbeddingProviderInterface):
    provider_id = "gemini"
    display_name = "Fake Gemini Embedder"

    def __init__(self, dims: int = 128) -> None:
        self._dims = dims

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
        return EmbeddingBatchResult(
            vectors=[_deterministic_vec(t, dimensions) for t in items],
            provider="gemini",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=10, total_tokens=10),
            latency_ms=1.0,
            request_id=request_id or uuid.uuid4().hex,
        )


class _ScriptedStructuredGemini(BaseLLMProvider):
    provider_id = "gemini"
    display_name = "Mock Gemini"
    supported_capabilities = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STRUCTURED_OUTPUT,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )

    def is_configured(self) -> bool:
        return True

    async def generate(self, request, *, provider_model_id: str, request_id: str):
        raise AssertionError("Expected structured_output call")

    async def generate_structured(
        self, request: AIGenerateRequest, *, provider_model_id: str, request_id: str
    ) -> AIGenerateResponse:
        payload = {
            "answer": "RAIHA uses PostgreSQL and Qdrant for grounded retrieval [C1].",
            "claims": [
                {
                    "statement": "RAIHA uses PostgreSQL and Qdrant.",
                    "citation_ids": ["C1"],
                }
            ],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "high",
        }
        return AIGenerateResponse(
            request_id=request_id,
            content=json.dumps(payload),
            provider="gemini",
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(input_tokens=100, output_tokens=40, total_tokens=140),
            latency_ms=5.0,
            finish_reason="STOP",
            structured_data=payload,
        )


def test_embedded_worker_flag_guards_production_and_pytest(
    monkeypatch: pytest.MonkeyPatch,
):
    base = get_settings()
    prod_settings = Settings(
        database_url=base.database_url,
        jwt_secret_key=base.jwt_secret_key,
        environment="production",
        _env_file=None,
    )
    assert prod_settings.should_run_embedded_worker is False

    # Under pytest, development mode keeps embedded worker off by default
    dev_in_pytest = Settings(
        database_url=base.database_url,
        jwt_secret_key=base.jwt_secret_key,
        environment="development",
        _env_file=None,
    )
    assert dev_in_pytest.should_run_embedded_worker is False

    # Outside pytest, development mode enables embedded worker cleanly
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    assert dev_in_pytest.should_run_embedded_worker is True


def test_full_pdf_lifecycle_ocr_and_embedding_disabled_visibility(
    client, db_session: Session, test_engine, isolated_storage: Path, monkeypatch
):
    auth = register_and_login(
        client, full_name="Lifecycle User", email="lifecycle@raiha.ai"
    )
    headers = _headers(auth["access_token"])

    base = get_settings()
    qdrant_url = base.qdrant_test_url or "http://127.0.0.1:6335"
    prefix = f"raiha_vis_{uuid.uuid4().hex[:6]}"
    enabled_settings = Settings(
        database_url=base.database_url,
        test_database_url=base.test_database_url,
        jwt_secret_key=base.jwt_secret_key,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=128,
        gemini_api_key="dummy-key",
        qdrant_url=qdrant_url,
        qdrant_collection_prefix=prefix,
        _env_file=None,
    )

    emb_reg = EmbeddingProviderRegistry()
    emb_reg.register(_FakeEmbedProvider(dims=128))
    emb_svc = EmbeddingService(
        registry=emb_reg,
        provider_id="gemini",
        model_id="gemini-embedding-001",
        dimensions=128,
        enabled=True,
    )
    vector_store = QdrantVectorStore(url=qdrant_url, collection_prefix=prefix)
    collection_name = vector_store.collection_name_for("gemini-embedding-001", 128)

    SessionFactory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    storage = LocalStorageBackend(isolated_storage)
    emb_pipeline = EmbeddingPipeline(
        embedding_service=emb_svc,
        vector_store=vector_store,
        settings=enabled_settings,
    )
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage,
        embedding_pipeline=emb_pipeline,
        vector_store=vector_store,
        settings=enabled_settings,
        worker_id="vis-worker-1",
    )

    # Wire semantic search & RAG endpoints to test store/settings
    search_svc = SemanticSearchService(
        embedding_service=emb_svc,
        vector_store=vector_store,
        settings=enabled_settings,
    )
    p_reg = ProviderRegistry()
    p_reg.register(_ScriptedStructuredGemini())
    m_reg = ModelRegistry(build_default_models())
    runtime = AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=ModelRouter(
            provider_registry=p_reg,
            model_registry=m_reg,
            policy=ModelPolicyConfig(default_model="gemini-3.8-flash", enable_fallback=False),
        ),
        rate_limiter=InMemoryAIRateLimiter(60),
    )
    rag_svc = RAGService(
        retriever=SemanticRetriever(search_service=search_svc, settings=enabled_settings),
        runtime=runtime,
        settings=enabled_settings,
    )
    monkeypatch.setattr("app.api.v1.documents.get_settings", lambda: enabled_settings)
    monkeypatch.setattr("app.services.processing_service.get_settings", lambda: enabled_settings)
    app.dependency_overrides[get_semantic_search_service] = lambda: search_svc
    app.dependency_overrides[get_rag_service] = lambda: rag_svc

    try:
        # 1. Upload real PDF
        pdf_path = isolated_storage.parent / "architecture.pdf"
        build_synthetic_pdf(
            pdf_path,
            [
                "RAIHA stores document chunks in PostgreSQL and vectors in Qdrant.",
                "Page two covers durable processing visibility and retries.",
            ],
            title="Architecture",
        )
        up = client.post(
            "/api/v1/documents/upload",
            headers=headers,
            files={"file": ("architecture.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]
        assert up.json()["processing_status"] == "queued"

        # List endpoint exposes embedding_enabled
        listed = client.get("/api/v1/documents", headers=headers)
        assert listed.status_code == 200
        assert listed.json()["embedding_enabled"] is True

        # 2. Worker executes extraction -> chunks -> queues embedding
        assert worker.run_once() is True
        st_mid = client.get(f"/api/v1/documents/{doc_id}/processing-status", headers=headers)
        assert st_mid.status_code == 200
        mid_json = st_mid.json()
        assert mid_json["processing_status"] == "completed"
        assert mid_json["embedding_status"] == "queued"
        assert mid_json["chunks_count"] >= 1
        assert mid_json["embedding_enabled"] is True

        # 3. Worker executes embedding -> Qdrant indexing
        assert worker.run_once() is True
        st_done = client.get(f"/api/v1/documents/{doc_id}/processing-status", headers=headers)
        assert st_done.status_code == 200
        done_json = st_done.json()
        assert done_json["processing_status"] == "completed"
        assert done_json["embedding_status"] == "completed"
        assert done_json["embedded_model"] == "gemini-embedding-001"
        assert done_json["embedded_dimensions"] == 128
        assert done_json["embedded_chunks_count"] == done_json["chunks_count"]

        # 4. Semantic search & grounded RAG succeed
        search_res = client.post(
            "/api/v1/search/semantic",
            headers=headers,
            json={"query": "Where does RAIHA store chunks and vectors?", "document_id": doc_id},
        )
        assert search_res.status_code == 200
        assert len(search_res.json()["results"]) >= 1

        rag_res = client.post(
            "/api/v1/ai/rag/answer",
            headers=headers,
            json={"question": "Where does RAIHA store vectors?", "document_id": doc_id},
        )
        assert rag_res.status_code == 200
        rag_body = rag_res.json()
        assert rag_body["grounding_status"] == "grounded"
        assert rag_body["verified_citations"][0]["document_id"] == doc_id

        # 5. OCR-required PDF reports requires_ocr safely
        scan_pdf = build_image_only_pdf(isolated_storage.parent / "scanned.pdf")
        up_scan = client.post(
            "/api/v1/documents/upload",
            headers=headers,
            files={"file": ("scanned.pdf", scan_pdf.read_bytes(), "application/pdf")},
        )
        assert up_scan.status_code == 201
        scan_id = up_scan.json()["id"]
        assert worker.run_once() is True
        st_scan = client.get(
            f"/api/v1/documents/{scan_id}/processing-status", headers=headers
        )
        assert st_scan.status_code == 200
        assert st_scan.json()["processing_status"] == "requires_ocr"
        assert st_scan.json()["latest_job"]["error_code"] == "REQUIRES_OCR"

        # 6. Disabled embeddings keeps embedding_enabled=False and blocks retry-embedding with 503
        disabled_settings = Settings(
            database_url=base.database_url,
            test_database_url=base.test_database_url,
            jwt_secret_key=base.jwt_secret_key,
            embedding_enabled=False,
            _env_file=None,
        )
        monkeypatch.setattr("app.api.v1.documents.get_settings", lambda: disabled_settings)
        monkeypatch.setattr("app.services.processing_service.get_settings", lambda: disabled_settings)
        retry_disabled = client.post(
            f"/api/v1/documents/{doc_id}/retry-embedding", headers=headers
        )
        assert retry_disabled.status_code == 503
        st_disabled = client.get(
            f"/api/v1/documents/{doc_id}/processing-status", headers=headers
        )
        assert st_disabled.status_code == 200
        assert st_disabled.json()["embedding_enabled"] is False
    finally:
        app.dependency_overrides.pop(get_semantic_search_service, None)
        app.dependency_overrides.pop(get_rag_service, None)
        raw_qdrant = QdrantClient(url=qdrant_url, timeout=10.0)
        try:
            raw_qdrant.delete_collection(collection_name)
        except Exception:
            pass
