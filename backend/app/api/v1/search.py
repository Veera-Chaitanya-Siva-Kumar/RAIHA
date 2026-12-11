"""Authenticated semantic vector search endpoint backed by PostgreSQL hydration."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.ai.core.exceptions import (
    AICoreError,
    AIRateLimitExceededError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
)
from app.ai.search import (
    SemanticSearchRequest,
    SemanticSearchResponse,
    SemanticSearchService,
    build_semantic_search_service,
)
from app.ai.vector_store import (
    VectorStoreCompatibilityError,
    VectorStoreConnectionError,
    VectorStoreError,
    VectorStoreOperationError,
)
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/search", tags=["Semantic Search"])


def get_semantic_search_service() -> SemanticSearchService:
    return build_semantic_search_service()


@router.post(
    "/semantic",
    response_model=SemanticSearchResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid search parameters or filter combination"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Forbidden document or project filter"},
        404: {"model": ErrorResponse, "description": "Document or project filter not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        503: {"model": ErrorResponse, "description": "Embeddings or Qdrant service unavailable"},
        504: {"model": ErrorResponse, "description": "Embedding provider timed out"},
    },
    summary="Execute tenant-isolated, PostgreSQL-hydrated semantic vector search",
)
async def semantic_search(
    payload: SemanticSearchRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    search_service: SemanticSearchService = Depends(get_semantic_search_service),
):
    request_id = getattr(http_request.state, "request_id", None) or uuid.uuid4().hex
    try:
        runtime.rate_limiter.check(str(current_user.id))
        return await search_service.search(
            db,
            request=payload,
            user=current_user,
            request_id=request_id,
        )
    except HTTPException:
        raise
    except (AIRateLimitExceededError, ProviderRateLimitError) as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc
    except ProviderTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=exc.message,
        ) from exc
    except (
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        ProviderUnavailableError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message,
        ) from exc
    except (
        VectorStoreConnectionError,
        VectorStoreOperationError,
        VectorStoreCompatibilityError,
        VectorStoreError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message,
        ) from exc
    except AICoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Semantic search failed due to an internal server error.",
        ) from exc
