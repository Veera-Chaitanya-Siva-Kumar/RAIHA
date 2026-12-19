"""PostgreSQL-hydrated semantic vector search with strict tenant isolation & stale filtering."""

from __future__ import annotations

import logging
import time
import uuid
from functools import lru_cache

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.core.exceptions import InvalidAIRequestError
from app.ai.embeddings import (
    EmbeddingService,
    EmbeddingTaskType,
    build_embedding_service,
)
from app.ai.search.schemas import (
    SemanticSearchHit,
    SemanticSearchRequest,
    SemanticSearchResponse,
)
from app.ai.vector_store import (
    QdrantVectorStore,
    VectorSearchHit,
    build_qdrant_vector_store,
)
from app.core.config import Settings, get_env_file_signature, get_settings
from app.models.document import Document
from app.models.ingestion import DocumentChunk
from app.models.user import User
from app.services import document_service
from app.services.project_service import get_project_for_user

logger = logging.getLogger("raiha.ai.search")
_MAX_OVERFETCH_PAGES = 3


class SemanticSearchService:
    """Executes user-isolated semantic search backed by Qdrant + PostgreSQL hydration."""

    def __init__(
        self,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_store: QdrantVectorStore | None = None,
        settings: Settings | None = None,
        max_overfetch_pages: int = _MAX_OVERFETCH_PAGES,
    ) -> None:
        active_settings = settings or get_settings()
        self.settings = active_settings
        self.embedding_service = embedding_service or build_embedding_service(
            active_settings
        )
        self.vector_store = vector_store or build_qdrant_vector_store(active_settings)
        self.max_overfetch_pages = max(1, max_overfetch_pages)

    def _validate_optional_filters(
        self,
        db: Session,
        *,
        request: SemanticSearchRequest,
        user: User,
    ) -> None:
        """Enforce PostgreSQL ownership on optional project/document filters before search."""
        if request.project_id is not None:
            project = get_project_for_user(db, project_id=request.project_id, user=user)
            if project.owner_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have permission to filter by this project.",
                )

        if request.document_id is not None:
            doc = document_service.get_document_for_user(
                db, document_id=request.document_id, user=user
            )
            if doc.owner_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have permission to filter by this document.",
                )
            if request.project_id is not None and doc.project_id != request.project_id:
                raise InvalidAIRequestError(
                    "Specified document does not belong to the specified project."
                )

    def _hydrate_and_filter_candidates(
        self,
        db: Session,
        *,
        candidates: list[VectorSearchHit],
        user: User,
        request: SemanticSearchRequest,
        active_model: str,
        active_dims: int,
        seen_chunk_ids: set[uuid.UUID],
    ) -> list[SemanticSearchHit]:
        """Hydrate candidate chunks from PostgreSQL and discard stale/unauthorized matches."""
        if not candidates:
            return []

        candidate_ids = [c.point_id for c in candidates]
        stmt = (
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.id.in_(candidate_ids),
                Document.owner_id == user.id,
                DocumentChunk.user_id == user.id,
            )
        )
        if request.document_id is not None:
            stmt = stmt.where(Document.id == request.document_id)
        if request.project_id is not None:
            stmt = stmt.where(Document.project_id == request.project_id)

        rows = db.execute(stmt).all()
        by_chunk_id: dict[uuid.UUID, tuple[DocumentChunk, Document]] = {
            chunk.id: (chunk, doc) for chunk, doc in rows
        }

        hydrated: list[SemanticSearchHit] = []
        for candidate in candidates:
            if candidate.point_id in seen_chunk_ids:
                continue

            row = by_chunk_id.get(candidate.point_id)
            if row is None:
                # Document/chunk deleted, unowned, or outside requested PG filter scope
                continue

            chunk, doc = row

            # Strict invariant checks: ownership, status, hash, model & dimensionality
            if doc.owner_id != user.id or chunk.user_id != user.id:
                continue
            if chunk.document_id != doc.id:
                continue
            if doc.processing_status != "completed" or doc.embedding_status != "completed":
                continue
            if chunk.embedded_at is None:
                continue
            if chunk.embedded_content_hash != chunk.content_hash:
                continue
            if (
                candidate.content_hash is not None
                and candidate.content_hash != chunk.content_hash
            ):
                continue
            if (
                chunk.embedding_model != active_model
                or chunk.embedding_dimensions != active_dims
            ):
                continue

            seen_chunk_ids.add(chunk.id)
            hydrated.append(
                SemanticSearchHit(
                    chunk_id=chunk.id,
                    document_id=doc.id,
                    document_name=doc.original_filename,
                    file_type=doc.file_type,
                    project_id=doc.project_id,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    score=candidate.score,
                    page_numbers=list(chunk.page_numbers or []),
                    start_char=chunk.start_char,
                    end_char=chunk.end_char,
                    token_count_estimate=chunk.token_count_estimate,
                )
            )
        return hydrated

    async def search(
        self,
        db: Session,
        *,
        request: SemanticSearchRequest,
        user: User,
        request_id: str | None = None,
    ) -> SemanticSearchResponse:
        """Embed query, run user-scoped Qdrant search with bounded over-fetch, and hydrate PG."""
        # Validate configuration early before issuing external provider calls
        t_total0 = time.perf_counter()
        self.embedding_service._validate_configuration()
        self._validate_optional_filters(db, request=request, user=user)

        active_model = self.embedding_service.model_id
        active_dims = self.embedding_service.dimensions

        t_emb0 = time.perf_counter()
        emb_result = await self.embedding_service.embed_texts(
            [request.query],
            task_type=EmbeddingTaskType.RETRIEVAL_QUERY,
            db=db,
            user_id=user.id,
            request_id=request_id,
        )
        embed_ms = (time.perf_counter() - t_emb0) * 1000.0
        query_vector = emb_result.vectors[0]

        collection_name = self.vector_store.collection_name_for(
            active_model, active_dims
        )
        fetch_size = min(max(request.limit * 3, 15), 60)
        collected: list[SemanticSearchHit] = []
        seen_chunk_ids: set[uuid.UUID] = set()
        qdrant_ms = 0.0
        hydrate_ms = 0.0

        for page_idx in range(self.max_overfetch_pages):
            offset = page_idx * fetch_size
            t_q0 = time.perf_counter()
            candidates = self.vector_store.search_filtered(
                collection_name,
                query_vector=query_vector,
                expected_dimensions=active_dims,
                user_id=user.id,
                project_id=request.project_id,
                document_ids=[request.document_id] if request.document_id else None,
                limit=fetch_size,
                offset=offset,
                score_threshold=request.score_threshold,
            )
            qdrant_ms += (time.perf_counter() - t_q0) * 1000.0
            if not candidates:
                break

            t_h0 = time.perf_counter()
            valid_hits = self._hydrate_and_filter_candidates(
                db,
                candidates=candidates,
                user=user,
                request=request,
                active_model=active_model,
                active_dims=active_dims,
                seen_chunk_ids=seen_chunk_ids,
            )
            hydrate_ms += (time.perf_counter() - t_h0) * 1000.0
            for hit in valid_hits:
                collected.append(hit)
                if len(collected) >= request.limit:
                    break

            if len(collected) >= request.limit or len(candidates) < fetch_size:
                break

        logger.info(
            "semantic_search request_id=%s embed_ms=%.1f qdrant_ms=%.1f pg_hydrate_ms=%.1f total_ms=%.1f hits=%d",
            request_id,
            embed_ms,
            qdrant_ms,
            hydrate_ms,
            (time.perf_counter() - t_total0) * 1000.0,
            min(len(collected), request.limit),
        )
        return SemanticSearchResponse(
            results=collected[: request.limit],
            total=len(collected[: request.limit]),
            limit=request.limit,
            model=active_model,
            dimensions=active_dims,
        )


@lru_cache(maxsize=2)
def _get_cached_semantic_search_service(
    _env_signature: tuple[int, int] | None,
) -> SemanticSearchService:
    return SemanticSearchService(settings=get_settings())


def build_semantic_search_service(
    settings: Settings | None = None,
) -> SemanticSearchService:
    """Construct or return cached SemanticSearchService from runtime application settings."""
    if settings is None:
        return _get_cached_semantic_search_service(get_env_file_signature())
    return SemanticSearchService(settings=settings)
