"""Typed exceptions for RAIHA's RAG Core retrieval and context assembly layer."""

from fastapi import status

from app.ai.core.exceptions import AICoreError


class RAGError(AICoreError):
    """Base exception for RAG retrieval, context assembly, and citation errors."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "RAG_ERROR"
    is_transient: bool = False
    is_permanent: bool = True


class RAGInvalidRequestError(RAGError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "RAG_INVALID_REQUEST"
    is_transient = False
    is_permanent = True


class RAGRetrievalError(RAGError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "RAG_RETRIEVAL_UNAVAILABLE"
    is_transient = True
    is_permanent = False


class RAGRerankingError(RAGError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "RAG_RERANKING_FAILED"
    is_transient = True
    is_permanent = False


class RAGMalformedOutputError(RAGError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "RAG_MALFORMED_OUTPUT"
    is_transient = False
    is_permanent = True
