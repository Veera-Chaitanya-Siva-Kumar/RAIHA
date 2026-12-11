"""PostgreSQL-hydrated semantic vector search service and schemas."""

from app.ai.search.schemas import (
    SemanticSearchHit,
    SemanticSearchRequest,
    SemanticSearchResponse,
)
from app.ai.search.service import (
    SemanticSearchService,
    build_semantic_search_service,
)

__all__ = [
    "SemanticSearchHit",
    "SemanticSearchRequest",
    "SemanticSearchResponse",
    "SemanticSearchService",
    "build_semantic_search_service",
]
