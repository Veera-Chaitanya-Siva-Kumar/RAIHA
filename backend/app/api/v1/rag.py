"""Authenticated grounded RAG answer generation endpoint."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.ai.core.exceptions import (
    AICoreError,
    AIRateLimitExceededError,
    ProviderNotConfiguredError,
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
from app.ai.rag import (
    RAGAnswerRequest,
    RAGAnswerResponse,
    RAGMalformedOutputError,
    RAGService,
    build_rag_service,
)
from app.ai.vector_store import VectorStoreError
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/ai/rag", tags=["RAG"])


def get_rag_service(runtime: AIRuntime = Depends(get_ai_runtime)) -> RAGService:
    return build_rag_service(runtime=runtime)


@router.post(
    "/answer",
    response_model=RAGAnswerResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request or filter mismatch"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Forbidden document or project filter"},
        404: {"model": ErrorResponse, "description": "Document, project, or model not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "Upstream authentication or malformed output error"},
        503: {"model": ErrorResponse, "description": "Embeddings, Qdrant, or AI provider unavailable"},
        504: {"model": ErrorResponse, "description": "Provider request timed out"},
    },
    summary="Generate a grounded RAG answer with verified citations from authorized documents",
)
async def answer_question(
    payload: RAGAnswerRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_rag_service),
):
    request_id = getattr(http_request.state, "request_id", None) or uuid.uuid4().hex
    try:
        runtime.rate_limiter.check(str(current_user.id))
        return await rag_service.answer_question(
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
    except RAGMalformedOutputError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=exc.message,
        ) from exc
    except (
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        ProviderNotConfiguredError,
        ProviderUnavailableError,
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
            detail="RAG answer generation failed due to an internal server error.",
        ) from exc
