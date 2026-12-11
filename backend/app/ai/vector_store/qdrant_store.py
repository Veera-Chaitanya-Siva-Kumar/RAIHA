"""Qdrant vector store implementation preserving PostgreSQL as source of truth."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

import httpx
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import (
    ResponseHandlingException,
    UnexpectedResponse,
)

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
from app.core.config import Settings, get_settings

_SAFE_COLLECTION_CHAR_RE = re.compile(r"[^a-z0-9_]+")
_PAYLOAD_INDEX_FIELDS = ("user_id", "document_id", "project_id")


def sanitize_collection_segment(value: str) -> str:
    """Normalize a prefix or model identifier into a Qdrant-safe collection segment."""
    normalized = _SAFE_COLLECTION_CHAR_RE.sub("_", value.strip().lower()).strip("_")
    normalized = re.sub(r"_+", "_", normalized)
    if not normalized:
        raise ValueError("Collection segment cannot be empty.")
    return normalized


def build_collection_name(prefix: str, model_id: str, dimensions: int) -> str:
    """Deterministically isolate Qdrant collections by prefix, model ID, and dimensionality."""
    if isinstance(dimensions, bool) or dimensions <= 0:
        raise ValueError("dimensions must be a positive integer.")
    clean_prefix = sanitize_collection_segment(prefix)
    clean_model = sanitize_collection_segment(model_id)
    return f"{clean_prefix}_{clean_model}_{dimensions}"


class QdrantVectorStore:
    """Encapsulates Qdrant collection management, upserts, deletions, and filtered queries."""

    def __init__(
        self,
        *,
        url: str,
        api_key: str | None = None,
        timeout_seconds: float = 15.0,
        collection_prefix: str = "raiha_chunks",
        client: QdrantClient | None = None,
    ) -> None:
        self._url = url
        self._timeout = timeout_seconds
        self.collection_prefix = sanitize_collection_segment(collection_prefix)
        self._client = (
            client
            if client is not None
            else QdrantClient(
                url=url,
                api_key=api_key,
                timeout=timeout_seconds,
                prefer_grpc=False,
            )
        )

    def collection_name_for(self, model_id: str, dimensions: int) -> str:
        return build_collection_name(self.collection_prefix, model_id, dimensions)

    @staticmethod
    def _translate_exception(
        exc: Exception, *, operation: str, collection_name: str | None = None
    ) -> VectorStoreError:
        if isinstance(exc, VectorStoreError):
            return exc
        if isinstance(exc, (ResponseHandlingException, httpx.TimeoutException, httpx.ConnectError)):
            return VectorStoreConnectionError(
                f"Vector store connection failed during {operation}.",
                collection_name=collection_name,
            )
        if isinstance(exc, (httpx.HTTPError, OSError, TimeoutError)):
            return VectorStoreConnectionError(
                f"Vector store transport failure during {operation}.",
                collection_name=collection_name,
            )
        if isinstance(exc, UnexpectedResponse):
            status_code = getattr(exc, "status_code", None)
            if status_code in (502, 503, 504):
                return VectorStoreConnectionError(
                    f"Vector store unavailable during {operation} (status {status_code}).",
                    collection_name=collection_name,
                )
            return VectorStoreOperationError(
                f"Vector store operation '{operation}' failed (status {status_code or 'unknown'}).",
                collection_name=collection_name,
            )
        return VectorStoreOperationError(
            f"Vector store operation '{operation}' failed.",
            collection_name=collection_name,
        )

    def health_check(self) -> VectorHealthStatus:
        """Check Qdrant connectivity without exposing URLs or credentials."""
        try:
            collections = self._client.get_collections()
            count = len(getattr(collections, "collections", []) or [])
            return VectorHealthStatus(
                status="healthy",
                detail="Qdrant vector database connected.",
                collections_count=count,
            )
        except Exception as exc:
            err = self._translate_exception(exc, operation="health_check")
            return VectorHealthStatus(
                status="unavailable",
                detail=err.message,
                collections_count=None,
            )

    def verify_collection_compatibility(
        self,
        collection_name: str,
        *,
        expected_dimensions: int,
        expected_distance: models.Distance = models.Distance.COSINE,
    ) -> None:
        """Verify an existing Qdrant collection strictly matches expected vectors & distance."""
        try:
            info = self._client.get_collection(collection_name=collection_name)
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="get_collection", collection_name=collection_name
            ) from exc

        vectors_cfg = getattr(getattr(getattr(info, "config", None), "params", None), "vectors", None)
        if not isinstance(vectors_cfg, models.VectorParams):
            raise VectorStoreCompatibilityError(
                f"Collection '{collection_name}' uses an incompatible vector configuration.",
                collection_name=collection_name,
            )

        if vectors_cfg.size != expected_dimensions:
            raise VectorStoreCompatibilityError(
                f"Collection '{collection_name}' dimension mismatch: "
                f"configured={expected_dimensions}, existing={vectors_cfg.size}.",
                collection_name=collection_name,
            )
        if vectors_cfg.distance != expected_distance:
            raise VectorStoreCompatibilityError(
                f"Collection '{collection_name}' distance metric mismatch: "
                f"expected={expected_distance.value}, existing={vectors_cfg.distance}.",
                collection_name=collection_name,
            )

    def ensure_collection(self, *, model_id: str, dimensions: int) -> str:
        """Ensure the model/dimension-scoped collection exists and passes compatibility checks."""
        collection_name = self.collection_name_for(model_id, dimensions)
        try:
            exists = self._client.collection_exists(collection_name=collection_name)
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="collection_exists", collection_name=collection_name
            ) from exc

        if exists:
            self.verify_collection_compatibility(
                collection_name, expected_dimensions=dimensions
            )
            return collection_name

        try:
            self._client.create_collection(
                collection_name=collection_name,
                vectors_config=models.VectorParams(
                    size=dimensions,
                    distance=models.Distance.COSINE,
                ),
            )
        except UnexpectedResponse as exc:
            # Handle race condition when two workers create the same collection simultaneously
            if getattr(exc, "status_code", None) == 409:
                self.verify_collection_compatibility(
                    collection_name, expected_dimensions=dimensions
                )
                return collection_name
            raise self._translate_exception(
                exc, operation="create_collection", collection_name=collection_name
            ) from exc
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="create_collection", collection_name=collection_name
            ) from exc

        for field_name in _PAYLOAD_INDEX_FIELDS:
            try:
                self._client.create_payload_index(
                    collection_name=collection_name,
                    field_name=field_name,
                    field_schema=models.PayloadSchemaType.KEYWORD,
                    wait=True,
                )
            except Exception as exc:
                raise self._translate_exception(
                    exc, operation="create_payload_index", collection_name=collection_name
                ) from exc

        return collection_name

    def upsert_points(
        self,
        collection_name: str,
        *,
        points: Sequence[VectorPointRecord],
        expected_dimensions: int,
    ) -> int:
        """Verify collection compatibility and deterministically upsert points with wait=True."""
        if not points:
            return 0

        self.verify_collection_compatibility(
            collection_name, expected_dimensions=expected_dimensions
        )

        qdrant_points: list[models.PointStruct] = []
        for record in points:
            if len(record.vector) != expected_dimensions:
                raise VectorStoreCompatibilityError(
                    f"Point vector dimension {len(record.vector)} does not match "
                    f"expected {expected_dimensions}.",
                    collection_name=collection_name,
                )
            qdrant_points.append(
                models.PointStruct(
                    id=str(record.point_id),
                    vector=record.vector,
                    payload=record.to_payload(),
                )
            )

        try:
            self._client.upsert(
                collection_name=collection_name,
                points=qdrant_points,
                wait=True,
            )
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="upsert", collection_name=collection_name
            ) from exc

        return len(qdrant_points)

    @staticmethod
    def _build_filter(
        *,
        user_id: uuid.UUID | None = None,
        document_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> models.Filter:
        conditions: list[models.Condition] = []
        if user_id is not None:
            conditions.append(
                models.FieldCondition(
                    key="user_id",
                    match=models.MatchValue(value=str(user_id)),
                )
            )
        if document_id is not None:
            conditions.append(
                models.FieldCondition(
                    key="document_id",
                    match=models.MatchValue(value=str(document_id)),
                )
            )
        if document_ids:
            conditions.append(
                models.FieldCondition(
                    key="document_id",
                    match=models.MatchAny(any=[str(did) for did in document_ids]),
                )
            )
        if project_id is not None:
            conditions.append(
                models.FieldCondition(
                    key="project_id",
                    match=models.MatchValue(value=str(project_id)),
                )
            )
        return models.Filter(must=conditions)

    def scroll_document_point_ids(
        self,
        collection_name: str,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> list[uuid.UUID]:
        """List existing Qdrant point UUIDs belonging to a document inside one collection."""
        try:
            if not self._client.collection_exists(collection_name=collection_name):
                return []
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="collection_exists", collection_name=collection_name
            ) from exc

        doc_filter = self._build_filter(user_id=user_id, document_id=document_id)
        point_ids: list[uuid.UUID] = []
        offset = None

        while True:
            try:
                records, next_offset = self._client.scroll(
                    collection_name=collection_name,
                    scroll_filter=doc_filter,
                    limit=256,
                    offset=offset,
                    with_payload=False,
                    with_vectors=False,
                )
            except Exception as exc:
                raise self._translate_exception(
                    exc, operation="scroll", collection_name=collection_name
                ) from exc

            for rec in records:
                point_ids.append(uuid.UUID(str(rec.id)))

            if next_offset is None:
                break
            offset = next_offset

        return point_ids

    def delete_by_document(
        self,
        collection_name: str,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> None:
        """Delete all points for a document inside one collection idempotently."""
        try:
            if not self._client.collection_exists(collection_name=collection_name):
                return
            doc_filter = self._build_filter(user_id=user_id, document_id=document_id)
            self._client.delete(
                collection_name=collection_name,
                points_selector=models.FilterSelector(filter=doc_filter),
                wait=True,
            )
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="delete_by_document", collection_name=collection_name
            ) from exc

    def delete_points_by_ids(
        self,
        collection_name: str,
        *,
        point_ids: Sequence[uuid.UUID | str],
    ) -> None:
        """Delete explicit Qdrant point IDs inside a collection idempotently."""
        if not point_ids:
            return
        try:
            if not self._client.collection_exists(collection_name=collection_name):
                return
            self._client.delete(
                collection_name=collection_name,
                points_selector=models.PointIdsList(
                    points=[str(pid) for pid in point_ids]
                ),
                wait=True,
            )
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="delete_points_by_ids", collection_name=collection_name
            ) from exc

    def delete_document_across_collections(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
    ) -> None:
        """Delete document points across all RAIHA-prefixed collections."""
        try:
            collections = self._client.get_collections()
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="get_collections"
            ) from exc

        prefix_pattern = f"{self.collection_prefix}_"
        for col in getattr(collections, "collections", []) or []:
            name = getattr(col, "name", "")
            if name.startswith(prefix_pattern):
                self.delete_by_document(
                    name, document_id=document_id, user_id=user_id
                )

    def search_filtered(
        self,
        collection_name: str,
        *,
        query_vector: list[float],
        expected_dimensions: int,
        user_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
        limit: int = 5,
        offset: int = 0,
        score_threshold: float | None = None,
    ) -> list[VectorSearchHit]:
        """Run a strictly user-scoped filtered similarity query (internal helper)."""
        try:
            if not self._client.collection_exists(collection_name=collection_name):
                return []
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="collection_exists", collection_name=collection_name
            ) from exc

        self.verify_collection_compatibility(
            collection_name, expected_dimensions=expected_dimensions
        )
        if len(query_vector) != expected_dimensions:
            raise VectorStoreCompatibilityError(
                f"Query vector dimension {len(query_vector)} does not match "
                f"expected {expected_dimensions}.",
                collection_name=collection_name,
            )

        query_filter = self._build_filter(
            user_id=user_id,
            project_id=project_id,
            document_ids=document_ids,
        )
        try:
            response = self._client.query_points(
                collection_name=collection_name,
                query=query_vector,
                query_filter=query_filter,
                limit=limit,
                offset=offset,
                score_threshold=score_threshold,
                with_payload=True,
                with_vectors=False,
            )
        except Exception as exc:
            raise self._translate_exception(
                exc, operation="query_points", collection_name=collection_name
            ) from exc

        hits: list[VectorSearchHit] = []
        for point in getattr(response, "points", []) or []:
            payload = getattr(point, "payload", None) or {}
            raw_doc_id = payload.get("document_id")
            raw_user_id = payload.get("user_id")
            if not raw_doc_id or not raw_user_id:
                continue
            raw_proj_id = payload.get("project_id")
            hits.append(
                VectorSearchHit(
                    point_id=uuid.UUID(str(point.id)),
                    score=float(point.score),
                    document_id=uuid.UUID(str(raw_doc_id)),
                    user_id=uuid.UUID(str(raw_user_id)),
                    project_id=uuid.UUID(str(raw_proj_id)) if raw_proj_id else None,
                    chunk_index=payload.get("chunk_index"),
                    content_hash=payload.get("content_hash"),
                )
            )
        return hits


def build_qdrant_vector_store(settings: Settings | None = None) -> QdrantVectorStore:
    """Construct QdrantVectorStore from application settings."""
    active_settings = settings or get_settings()
    return QdrantVectorStore(
        url=active_settings.qdrant_url,
        api_key=active_settings.qdrant_api_key.get_secret_value()
        if active_settings.qdrant_api_key
        else None,
        timeout_seconds=active_settings.qdrant_timeout_seconds,
        collection_prefix=active_settings.qdrant_collection_prefix,
    )
