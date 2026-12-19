"""Backend API and security tests for Phase 2.1 Knowledge Base workspace."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.api.v1.knowledge_base import get_kb_vector_store
from app.main import app
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentExtraction,
    DocumentProcessingJob,
)
from tests.conftest import register_and_login


class _StubHealthyStore:
    def get_collection_overview(self, *, model_id: str, dimensions: int, user_id: uuid.UUID):
        return {
            "qdrant_status": "healthy",
            "qdrant_detail": "Qdrant vector database connected.",
            "collections_count": 1,
            "collection_name": f"raiha_chunks_{model_id.replace('-', '_')}_{dimensions}",
            "collection_exists": True,
            "collection_compatible": True,
            "collection_points_count": 12,
            "collection_indexed_vectors_count": 12,
            "user_vectors_count": 2,
        }


class _StubUnavailableStore:
    def get_collection_overview(self, *, model_id: str, dimensions: int, user_id: uuid.UUID):
        return {
            "qdrant_status": "unavailable",
            "qdrant_detail": "Vector store connection failed during health_check.",
            "collections_count": None,
            "collection_name": f"raiha_chunks_{model_id.replace('-', '_')}_{dimensions}",
            "collection_exists": False,
            "collection_compatible": None,
            "collection_points_count": None,
            "collection_indexed_vectors_count": None,
            "user_vectors_count": None,
        }


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_knowledge_base_endpoints_require_authentication(client):
    assert client.get("/api/v1/knowledge-base/overview").status_code == 401
    assert client.get("/api/v1/knowledge-base/jobs").status_code == 401
    assert (
        client.get(
            f"/api/v1/knowledge-base/documents/{uuid.uuid4()}/extraction"
        ).status_code
        == 401
    )


def test_knowledge_base_overview_extraction_jobs_and_tenant_isolation(
    client, db_session: Session
):
    auth_a = register_and_login(
        client, full_name="Owner A", email="kb-owner-a@raiha.ai"
    )
    auth_b = register_and_login(
        client, full_name="Owner B", email="kb-owner-b@raiha.ai"
    )
    user_a_id = uuid.UUID(auth_a["user"]["id"])
    headers_a = _headers(auth_a["access_token"])
    headers_b = _headers(auth_b["access_token"])

    now = datetime.now(timezone.utc)
    doc_indexed = Document(
        filename="indexed.pdf",
        original_filename="Architecture Spec.pdf",
        file_type="PDF",
        mime_type="application/pdf",
        file_size=4096,
        storage_path=f"uploads/{user_a_id}/indexed.pdf",
        owner_id=user_a_id,
        processing_status="completed",
        embedding_status="completed",
        embedded_model="gemini-embedding-001",
        embedded_dimensions=1536,
        embedded_at=now,
    )
    doc_failed = Document(
        filename="broken.pdf",
        original_filename="Corrupt Scan.pdf",
        file_type="PDF",
        mime_type="application/pdf",
        file_size=1024,
        storage_path=f"uploads/{user_a_id}/broken.pdf",
        owner_id=user_a_id,
        processing_status="failed",
        embedding_status="pending",
    )
    db_session.add_all([doc_indexed, doc_failed])
    db_session.flush()

    full_text = "RAIHA Knowledge Base normalized text. " + ("x" * 900)
    db_session.add(
        DocumentExtraction(
            document_id=doc_indexed.id,
            user_id=user_a_id,
            normalized_text=full_text,
            page_count=3,
            word_count=120,
            char_count=len(full_text),
            source_metadata={"extractor": "pypdf", "pages_with_text": 3},
        )
    )

    h0 = hashlib.sha256(b"chunk-0").hexdigest()
    h1 = hashlib.sha256(b"chunk-1").hexdigest()
    db_session.add_all(
        [
            DocumentChunk(
                document_id=doc_indexed.id,
                user_id=user_a_id,
                chunk_index=0,
                content="First chunk about vector search.",
                page_numbers=[1],
                start_char=0,
                end_char=32,
                token_count_estimate=6,
                content_hash=h0,
                embedding_model="gemini-embedding-001",
                embedding_dimensions=1536,
                embedded_content_hash=h0,
                embedded_at=now,
            ),
            DocumentChunk(
                document_id=doc_indexed.id,
                user_id=user_a_id,
                chunk_index=1,
                content="Second chunk about embeddings.",
                page_numbers=[2, 3],
                start_char=33,
                end_char=63,
                token_count_estimate=5,
                content_hash=h1,
                embedding_model="gemini-embedding-001",
                embedding_dimensions=1536,
                embedded_content_hash=h1,
                embedded_at=now,
            ),
        ]
    )

    db_session.add_all(
        [
            DocumentProcessingJob(
                document_id=doc_indexed.id,
                user_id=user_a_id,
                job_type="extraction",
                status="completed",
                attempt_count=1,
                max_attempts=3,
                completed_at=now,
            ),
            DocumentProcessingJob(
                document_id=doc_indexed.id,
                user_id=user_a_id,
                job_type="embedding",
                status="completed",
                attempt_count=1,
                max_attempts=3,
                completed_at=now,
            ),
            DocumentProcessingJob(
                document_id=doc_failed.id,
                user_id=user_a_id,
                job_type="extraction",
                status="failed",
                attempt_count=3,
                max_attempts=3,
                error_code="MALFORMED_PDF",
                error_message="Traceback in C:\\secret\\path\\worker.py",
            ),
        ]
    )
    db_session.commit()

    app.dependency_overrides[get_kb_vector_store] = lambda: _StubHealthyStore()
    try:
        # Overview for Owner A
        ov_a = client.get("/api/v1/knowledge-base/overview", headers=headers_a)
        assert ov_a.status_code == 200
        data_a = ov_a.json()
        assert data_a["total_documents"] == 2
        assert data_a["indexed_documents"] == 1
        assert data_a["extracted_documents"] == 1
        assert data_a["processing_documents"] == 0
        assert data_a["failed_documents"] == 1
        assert data_a["total_chunks"] == 2
        assert data_a["embedded_chunks"] == 2
        assert data_a["total_jobs"] == 3
        assert data_a["completed_jobs"] == 2
        assert data_a["failed_jobs"] == 1
        assert data_a["qdrant_status"] == "healthy"
        assert data_a["user_vectors_count"] == 2
        assert data_a["last_indexed_at"] is not None

        # Tenant isolation in overview for Owner B
        ov_b = client.get("/api/v1/knowledge-base/overview", headers=headers_b)
        assert ov_b.status_code == 200
        assert ov_b.json()["total_documents"] == 0
        assert ov_b.json()["total_chunks"] == 0
        assert ov_b.json()["failed_jobs"] == 0

        # Extraction bounded text & metadata
        ext_res = client.get(
            f"/api/v1/knowledge-base/documents/{doc_indexed.id}/extraction?max_chars=500",
            headers=headers_a,
        )
        assert ext_res.status_code == 200
        ext = ext_res.json()
        assert ext["has_extraction"] is True
        assert ext["truncated"] is True
        assert ext["returned_chars"] == 500
        assert ext["total_chars"] == len(full_text)
        assert ext["chunks_count"] == 2
        assert ext["embedded_chunks_count"] == 2
        assert ext["source_metadata"]["extractor"] == "pypdf"

        # Extraction without completed text (doc_failed)
        ext_empty = client.get(
            f"/api/v1/knowledge-base/documents/{doc_failed.id}/extraction",
            headers=headers_a,
        )
        assert ext_empty.status_code == 200
        assert ext_empty.json()["has_extraction"] is False
        assert ext_empty.json()["normalized_text"] is None

        # Cross-tenant extraction forbidden
        ext_b = client.get(
            f"/api/v1/knowledge-base/documents/{doc_indexed.id}/extraction",
            headers=headers_b,
        )
        assert ext_b.status_code == 403

        # Jobs listing, filtering, sanitization, and pagination
        jobs_all = client.get("/api/v1/knowledge-base/jobs", headers=headers_a)
        assert jobs_all.status_code == 200
        assert jobs_all.json()["total"] == 3

        jobs_failed = client.get(
            "/api/v1/knowledge-base/jobs?status=failed&job_type=extraction&search=Corrupt",
            headers=headers_a,
        )
        assert jobs_failed.status_code == 200
        failed_body = jobs_failed.json()
        assert failed_body["total"] == 1
        item = failed_body["items"][0]
        assert item["document_name"] == "Corrupt Scan.pdf"
        assert item["error_code"] == "MALFORMED_PDF"
        assert "C:\\" not in (item["error_message"] or "")
        assert "Traceback" not in (item["error_message"] or "")

        # Tenant isolation in jobs list
        jobs_b = client.get("/api/v1/knowledge-base/jobs", headers=headers_b)
        assert jobs_b.status_code == 200
        assert jobs_b.json()["total"] == 0

        # Invalid query parameters rejected cleanly
        assert (
            client.get(
                "/api/v1/knowledge-base/jobs?status=bogus", headers=headers_a
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/v1/knowledge-base/jobs?limit=500", headers=headers_a
            ).status_code
            == 422
        )

        # Unavailable Qdrant degrades gracefully with 200 and status="unavailable"
        app.dependency_overrides[get_kb_vector_store] = lambda: _StubUnavailableStore()
        ov_down = client.get("/api/v1/knowledge-base/overview", headers=headers_a)
        assert ov_down.status_code == 200
        assert ov_down.json()["qdrant_status"] == "unavailable"
        assert ov_down.json()["total_documents"] == 2
    finally:
        app.dependency_overrides.clear()
