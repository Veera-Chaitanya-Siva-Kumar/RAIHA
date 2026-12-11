"""RAG retriever delegating strictly to SemanticSearchService for PG-hydrated hits."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.ai.rag.interfaces import RetrieverInterface
from app.ai.search import (
    SemanticSearchHit,
    SemanticSearchRequest,
    SemanticSearchService,
    build_semantic_search_service,
)
from app.core.config import Settings, get_settings
from app.models.user import User

logger = logging.getLogger("raiha.ai.rag.retriever")


class SemanticRetriever(RetrieverInterface):
    """Tenant-isolated retriever reusing SemanticSearchService without duplicating queries."""

    def __init__(
        self,
        *,
        search_service: SemanticSearchService | None = None,
        settings: Settings | None = None,
    ) -> None:
        active_settings = settings or get_settings()
        self.settings = active_settings
        self.search_service = search_service or build_semantic_search_service(
            active_settings
        )
        self.max_retrieved_chunks = active_settings.rag_max_retrieved_chunks

    async def retrieve(
        self,
        db: Session,
        *,
        user: User,
        question: str,
        limit: int,
        document_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        score_threshold: float | None = None,
        request_id: str | None = None,
    ) -> tuple[list[SemanticSearchHit], str, int]:
        """Retrieve authorized, PG-hydrated chunks without logging query or chunk text."""
        effective_limit = max(1, min(limit, self.max_retrieved_chunks, 20))
        search_req = SemanticSearchRequest(
            query=question,
            limit=effective_limit,
            document_id=document_id,
            project_id=project_id,
            score_threshold=score_threshold,
        )
        response = await self.search_service.search(
            db,
            request=search_req,
            user=user,
            request_id=request_id,
        )
        logger.debug(
            "RAG retrieval completed (user_id=%s, results=%d, model=%s, dims=%d)",
            user.id,
            len(response.results),
            response.model,
            response.dimensions,
        )
        return response.results, response.model, response.dimensions
