"""Qdrant vector store abstraction and exception types."""

from app.ai.vector_store.exceptions import (
    VectorStoreCompatibilityError,
    VectorStoreConnectionError,
    VectorStoreError,
    VectorStoreOperationError,
)
from app.ai.vector_store.models import (
    VectorHealthStatus,
    VectorPointRecord,
    VectorSearchHit,
)
from app.ai.vector_store.qdrant_store import (
    QdrantVectorStore,
    build_collection_name,
    build_qdrant_vector_store,
    sanitize_collection_segment,
)

__all__ = [
    "QdrantVectorStore",
    "VectorHealthStatus",
    "VectorPointRecord",
    "VectorSearchHit",
    "VectorStoreCompatibilityError",
    "VectorStoreConnectionError",
    "VectorStoreError",
    "VectorStoreOperationError",
    "build_collection_name",
    "build_qdrant_vector_store",
    "sanitize_collection_segment",
]
