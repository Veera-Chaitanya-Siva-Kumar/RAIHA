"""Data models for Qdrant vector records and health checks (no raw document text)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class VectorPointRecord:
    """Vector record indexed in Qdrant using DocumentChunk.id as the deterministic point ID."""

    point_id: uuid.UUID
    vector: list[float]
    user_id: uuid.UUID
    document_id: uuid.UUID
    project_id: uuid.UUID | None
    chunk_index: int
    embedding_model: str
    embedding_dimensions: int
    content_hash: str

    def to_payload(self) -> dict[str, Any]:
        """Serialize minimal, non-sensitive ownership & provenance metadata only."""
        payload: dict[str, Any] = {
            "user_id": str(self.user_id),
            "document_id": str(self.document_id),
            "chunk_id": str(self.point_id),
            "chunk_index": self.chunk_index,
            "embedding_model": self.embedding_model,
            "embedding_dimensions": self.embedding_dimensions,
            "content_hash": self.content_hash,
        }
        if self.project_id is not None:
            payload["project_id"] = str(self.project_id)
        return payload


@dataclass(frozen=True)
class VectorSearchHit:
    """Internal similarity search match returned by the vector store before PG hydration."""

    point_id: uuid.UUID
    score: float
    document_id: uuid.UUID
    user_id: uuid.UUID
    project_id: uuid.UUID | None
    chunk_index: int | None
    content_hash: str | None


@dataclass(frozen=True)
class VectorHealthStatus:
    """Sanitized health summary for Qdrant connectivity (never exposes secrets or URLs)."""

    status: str
    detail: str
    collections_count: int | None = None
