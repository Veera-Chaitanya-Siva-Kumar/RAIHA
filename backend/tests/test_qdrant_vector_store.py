"""Stage 3C tests for QdrantVectorStore against qdrant-test container and mocked errors."""

from __future__ import annotations

import hashlib
import uuid
from unittest.mock import MagicMock

import httpx
import pytest
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse

from app.ai.vector_store import (
    QdrantVectorStore,
    VectorPointRecord,
    VectorStoreCompatibilityError,
    VectorStoreConnectionError,
    VectorStoreOperationError,
    build_collection_name,
)
from app.core.config import get_settings


def _test_qdrant_url() -> str:
    return get_settings().qdrant_test_url or "http://127.0.0.1:6335"


def _unit_vector(seed: str, dims: int = 16) -> list[float]:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    raw = [((digest[i % len(digest)] / 255.0) - 0.5) for i in range(dims)]
    norm = sum(x * x for x in raw) ** 0.5 or 1.0
    return [x / norm for x in raw]


@pytest.fixture()
def qdrant_store():
    url = _test_qdrant_url()
    prefix = f"raiha_c3_{uuid.uuid4().hex[:8]}"
    client = QdrantClient(url=url, timeout=10.0, prefer_grpc=False)
    store = QdrantVectorStore(
        url=url,
        collection_prefix=prefix,
        client=client,
    )
    yield store, client, prefix
    # Best-effort cleanup of test collections created under this ephemeral prefix
    try:
        cols = client.get_collections().collections
        for col in cols:
            if col.name.startswith(f"{prefix}_"):
                client.delete_collection(col.name)
    except Exception:
        pass


def test_deterministic_collection_naming():
    assert (
        build_collection_name("raiha_chunks", "gemini-embedding-001", 1536)
        == "raiha_chunks_gemini_embedding_001_1536"
    )
    assert (
        build_collection_name("RAIHA-Chunks", "nomic-embed-text:latest", 768)
        == "raiha_chunks_nomic_embed_text_latest_768"
    )
    with pytest.raises(ValueError):
        build_collection_name("raiha", "gemini-embedding-001", 0)


def test_qdrant_collection_upsert_filter_and_delete(qdrant_store):
    store, client, _prefix = qdrant_store

    health = store.health_check()
    assert health.status == "healthy"
    assert "http://" not in health.detail

    col = store.ensure_collection(model_id="gemini-embedding-001", dimensions=16)
    # Re-calling ensure_collection is idempotent
    assert store.ensure_collection(model_id="gemini-embedding-001", dimensions=16) == col

    info = client.get_collection(col)
    assert info.config.params.vectors.size == 16
    assert info.config.params.vectors.distance == models.Distance.COSINE

    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    proj_a = uuid.uuid4()
    chunk_a0 = uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_a}:0")
    chunk_a1 = uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_a}:1")
    chunk_b0 = uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_b}:0")

    records = [
        VectorPointRecord(
            point_id=chunk_a0,
            vector=_unit_vector("alpha contract"),
            user_id=user_a,
            document_id=doc_a,
            project_id=proj_a,
            chunk_index=0,
            embedding_model="gemini-embedding-001",
            embedding_dimensions=16,
            content_hash="h_a0",
        ),
        VectorPointRecord(
            point_id=chunk_a1,
            vector=_unit_vector("beta specification"),
            user_id=user_a,
            document_id=doc_a,
            project_id=proj_a,
            chunk_index=1,
            embedding_model="gemini-embedding-001",
            embedding_dimensions=16,
            content_hash="h_a1",
        ),
        VectorPointRecord(
            point_id=chunk_b0,
            vector=_unit_vector("alpha contract"),
            user_id=user_b,
            document_id=doc_b,
            project_id=None,
            chunk_index=0,
            embedding_model="gemini-embedding-001",
            embedding_dimensions=16,
            content_hash="h_b0",
        ),
    ]
    assert store.upsert_points(col, points=records, expected_dimensions=16) == 3
    # Deterministic re-upsert replaces in place without duplicates
    assert store.upsert_points(col, points=[records[0]], expected_dimensions=16) == 1

    # Verify Qdrant payload has only non-sensitive IDs/hashes (no raw text keys)
    retrieved = client.retrieve(col, ids=[str(chunk_a0)], with_payload=True, with_vectors=False)
    assert len(retrieved) == 1
    payload = retrieved[0].payload
    assert payload == {
        "user_id": str(user_a),
        "document_id": str(doc_a),
        "project_id": str(proj_a),
        "chunk_id": str(chunk_a0),
        "chunk_index": 0,
        "embedding_model": "gemini-embedding-001",
        "embedding_dimensions": 16,
        "content_hash": "h_a0",
    }
    assert "content" not in payload
    assert "normalized_text" not in payload

    # User-filtered query returns only user_a chunks
    hits_a = store.search_filtered(
        col,
        query_vector=_unit_vector("alpha contract"),
        expected_dimensions=16,
        user_id=user_a,
        project_id=proj_a,
        limit=10,
    )
    assert {h.point_id for h in hits_a} == {chunk_a0, chunk_a1}

    # Scroll & delete by point IDs
    scrolled = store.scroll_document_point_ids(col, document_id=doc_a, user_id=user_a)
    assert set(scrolled) == {chunk_a0, chunk_a1}
    store.delete_points_by_ids(col, point_ids=[chunk_a1])
    assert set(store.scroll_document_point_ids(col, document_id=doc_a)) == {chunk_a0}

    # Delete remaining doc_a points without touching user_b's doc_b
    store.delete_by_document(col, document_id=doc_a, user_id=user_a)
    assert store.scroll_document_point_ids(col, document_id=doc_a) == []
    assert store.scroll_document_point_ids(col, document_id=doc_b) == [chunk_b0]


def test_incompatible_collection_rejected(qdrant_store):
    store, client, _prefix = qdrant_store
    col = store.ensure_collection(model_id="gemini-embedding-001", dimensions=16)

    with pytest.raises(VectorStoreCompatibilityError):
        store.verify_collection_compatibility(col, expected_dimensions=32)

    with pytest.raises(VectorStoreCompatibilityError):
        store.upsert_points(
            col,
            points=[
                VectorPointRecord(
                    point_id=uuid.uuid4(),
                    vector=[0.1] * 32,
                    user_id=uuid.uuid4(),
                    document_id=uuid.uuid4(),
                    project_id=None,
                    chunk_index=0,
                    embedding_model="gemini-embedding-001",
                    embedding_dimensions=32,
                    content_hash="x",
                )
            ],
            expected_dimensions=32,
        )

    # Wrong distance metric collection rejected loudly
    euclid_col = f"{store.collection_prefix}_euclid_16"
    client.create_collection(
        euclid_col,
        vectors_config=models.VectorParams(size=16, distance=models.Distance.EUCLID),
    )
    with pytest.raises(VectorStoreCompatibilityError):
        store.verify_collection_compatibility(euclid_col, expected_dimensions=16)


def test_qdrant_error_translation():
    broken_client = MagicMock()
    broken_client.get_collections.side_effect = httpx.ConnectError("connection refused")
    store = QdrantVectorStore(url="http://127.0.0.1:6999", client=broken_client)

    health = store.health_check()
    assert health.status == "unavailable"
    assert "6999" not in health.detail

    broken_client.collection_exists.side_effect = httpx.ConnectError("down")
    with pytest.raises(VectorStoreConnectionError):
        store.ensure_collection(model_id="gemini-embedding-001", dimensions=16)

    op_client = MagicMock()
    op_client.collection_exists.return_value = True
    op_client.get_collection.side_effect = UnexpectedResponse(
        status_code=500, reason_phrase="Internal Error", content=b"boom", headers={}
    )
    op_store = QdrantVectorStore(url="http://127.0.0.1:6335", client=op_client)
    with pytest.raises(VectorStoreOperationError):
        op_store.ensure_collection(model_id="gemini-embedding-001", dimensions=16)
