"""Qdrant vector store implementation preserving PostgreSQL as source of truth."""

from __future__ import annotations

import re
import threading
import time
import uuid
from collections.abc import Sequence
from functools import lru_cache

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
from app.core.config import Settings, get_env_file_signature, get_settings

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
        compatibility_ttl_seconds: float = 60.0,
    ) -> None:
        self._url = url
        self._timeout = timeout_seconds
        self.collection_prefix = sanitize_collection_segment(collection_prefix)
        self._compat_ttl = max(0.0, compatibility_ttl_seconds)
        self._compat_lock = threading.Lock()
        self._compat_cache: dict[tuple[str, int, str], float] = {}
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

    def _is_collection_compat_cached(
        self,
        collection_name: str,
        expected_dimensions: int,
        expected_distance: models.Distance,
    ) -> bool:
        if self._compat_ttl <= 0:
            return False
        key = (collection_name, expected_dimensions, expected_distance.value)
        with self._compat_lock:
            expires_at = self._compat_cache.get(key)
            if expires_at is None:
                return False
            if time.monotonic() >= expires_at:
                self._compat_cache.pop(key, None)
                return False
            return True

    def _mark_collection_compat_cached(
        self,
        collection_name: str,
        expected_dimensions: int,
        expected_distance: models.Distance,
    ) -> None:
        if self._compat_ttl <= 0:
            return
        key = (collection_name, expected_dimensions, expected_distance.value)
        with self._compat_lock:
            self._compat_cache[key] = time.monotonic() + self._compat_ttl

    def _invalidate_collection_cache(self, collection_name: str | None = None) -> None:
        with self._compat_lock:
            if collection_name is None:
                self._compat_cache.clear()
            else:
                for k in [k for k in self._compat_cache if k[0] == collection_name]:
                    self._compat_cache.pop(k, None)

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

    def get_collection_overview(
        self,
        *,
        model_id: str,
        dimensions: int,
        user_id: uuid.UUID,
    ) -> dict[str, object]:
        """Return safe, user-scoped Qdrant health and collection stats."""
        health = self.health_check()
        collection_name = self.collection_name_for(model_id, dimensions)
        if health.status != "healthy":
            return {
                "qdrant_status": health.status,
                "qdrant_detail": health.detail,
                "collections_count": None,
                "collection_name": collection_name,
                "collection_exists": False,
                "collection_compatible": None,
                "collection_points_count": None,
                "collection_indexed_vectors_count": None,
                "user_vectors_count": None,
            }

        try:
            exists = bool(
                self._client.collection_exists(collection_name=collection_name)
            )
        except Exception as exc:
            err = self._translate_exception(
                exc, operation="collection_exists", collection_name=collection_name
            )
            return {
                "qdrant_status": "unavailable",
                "qdrant_detail": err.message,
                "collections_count": health.collections_count,
                "collection_name": collection_name,
                "collection_exists": False,
                "collection_compatible": None,
                "collection_points_count": None,
                "collection_indexed_vectors_count": None,
                "user_vectors_count": None,
            }

        if not exists:
            return {
                "qdrant_status": "healthy",
                "qdrant_detail": "Qdrant connected; collection will be created on first indexed document.",
                "collections_count": health.collections_count,
                "collection_name": collection_name,
                "collection_exists": False,
                "collection_compatible": None,
                "collection_points_count": 0,
                "collection_indexed_vectors_count": 0,
                "user_vectors_count": 0,
            }

        compatible = True
        detail = health.detail
        try:
            self.verify_collection_compatibility(
                collection_name, expected_dimensions=dimensions
            )
        except VectorStoreCompatibilityError as exc:
            compatible = False
            detail = exc.message

        points_count: int | None = None
        indexed_vectors_count: int | None = None
        user_vectors_count: int | None = None
        try:
            info = self._client.get_collection(collection_name=collection_name)
            raw_points = getattr(info, "points_count", None)
            raw_indexed = getattr(info, "indexed_vectors_count", None)
            points_count = int(raw_points) if raw_points is not None else None
            indexed_vectors_count = (
                int(raw_indexed) if raw_indexed is not None else points_count
            )
            count_res = self._client.count(
                collection_name=collection_name,
                count_filter=self._build_filter(user_id=user_id),
                exact=True,
            )
            raw_user_cnt = getattr(count_res, "count", None)
            user_vectors_count = int(raw_user_cnt) if raw_user_cnt is not None else None
        except Exception as exc:
            err = self._translate_exception(
                exc, operation="collection_stats", collection_name=collection_name
            )
            detail = err.message

        return {
            "qdrant_status": "healthy",
            "qdrant_detail": detail,
            "collections_count": health.collections_count,
            "collection_name": collection_name,
            "collection_exists": True,
            "collection_compatible": compatible,
            "collection_points_count": points_count,
            "collection_indexed_vectors_count": indexed_vectors_count,
            "user_vectors_count": user_vectors_count,
        }

    def update_document_project_payload(
        self,
        collection_name: str,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        project_id: uuid.UUID | None,
    ) -> None:
        """Update payload project_id for an indexed document without re-embedding."""
        try:
            if not self._client.collection_exists(collection_name=collection_name):
                return
            self._client.set_payload(
                collection_name=collection_name,
                payload={"project_id": str(project_id) if project_id is not None else None},
                points=models.FilterSelector(
                    filter=self._build_filter(user_id=user_id, document_id=document_id)
                ),
                wait=True,
            )
        except Exception:
            # Best-effort payload sync; PostgreSQL remains source of truth for project filtering
            pass

    def verify_collection_compatibility(
        self,
        collection_name: str,
        *,
        expected_dimensions: int,
        expected_distance: models.Distance = models.Distance.COSINE,
    ) -> None:
        """Verify an existing Qdrant collection strictly matches expected vectors & distance."""
        if self._is_collection_compat_cached(
            collection_name, expected_dimensions, expected_distance
        ):
            return

        try:
            info = self._client.get_collection(collection_name=collection_name)
        except Exception as exc:
            self._invalidate_collection_cache(collection_name)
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
        self._mark_collection_compat_cached(
            collection_name, expected_dimensions, expected_distance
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
        if not self._is_collection_compat_cached(
            collection_name, expected_dimensions, models.Distance.COSINE
        ):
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


@lru_cache(maxsize=2)
def _get_cached_qdrant_vector_store(
    _env_signature: tuple[int, int] | None,
) -> QdrantVectorStore:
    active_settings = get_settings()
    return QdrantVectorStore(
        url=active_settings.qdrant_url,
        api_key=active_settings.qdrant_api_key.get_secret_value()
        if active_settings.qdrant_api_key
        else None,
        timeout_seconds=active_settings.qdrant_timeout_seconds,
        collection_prefix=active_settings.qdrant_collection_prefix,
        compatibility_ttl_seconds=active_settings.qdrant_compatibility_ttl_seconds,
    )


def build_qdrant_vector_store(settings: Settings | None = None) -> QdrantVectorStore:
    """Construct or return cached QdrantVectorStore reusing HTTP keep-alive connections."""
    if settings is None:
        return _get_cached_qdrant_vector_store(get_env_file_signature())
    return QdrantVectorStore(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value()
        if settings.qdrant_api_key
        else None,
        timeout_seconds=settings.qdrant_timeout_seconds,
        collection_prefix=settings.qdrant_collection_prefix,
        compatibility_ttl_seconds=settings.qdrant_compatibility_ttl_seconds,
    )
