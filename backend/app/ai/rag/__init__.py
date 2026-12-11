"""Foundational Stage 4A–4C RAG retrieval, reranking, context assembly & grounded answers."""

from app.ai.rag.answer_validator import AnswerCitationValidator, ValidatedAnswerResult
from app.ai.rag.citation_manager import CitationManager
from app.ai.rag.context_builder import (
    UNTRUSTED_CONTEXT_BOUNDARY_NOTICE,
    RAGContextBuilder,
)
from app.ai.rag.exceptions import (
    RAGError,
    RAGInvalidRequestError,
    RAGMalformedOutputError,
    RAGRerankingError,
    RAGRetrievalError,
)
from app.ai.rag.generator import GroundedAnswerGenerator
from app.ai.rag.interfaces import (
    ContextBuilderInterface,
    RerankerInterface,
    RetrieverInterface,
)
from app.ai.rag.prompts import GROUNDED_SYSTEM_PROMPT, build_grounded_user_prompt
from app.ai.rag.reranker import (
    BaselineReranker,
    LocalCrossEncoderReranker,
    build_reranker,
    normalize_and_deduplicate_candidates,
)
from app.ai.rag.retriever import SemanticRetriever
from app.ai.rag.schemas import (
    CitationReference,
    CitationValidationReport,
    CitationValidationStatus,
    ContextBudgetReport,
    ContextChunkItem,
    ContextOrderingStrategy,
    ExcludedChunkReason,
    ExcludedChunkRecord,
    GroundingStatus,
    RAGAnswerRequest,
    RAGAnswerResponse,
    RAGContextPackage,
    RAGGenerationMetadata,
    RAGQueryRequest,
    RAGRetrievalConfig,
    RankedCandidate,
    RerankingReport,
    RerankingStatus,
    ValidatedClaim,
)
from app.ai.rag.service import RAGService, build_rag_service

__all__ = [
    "AnswerCitationValidator",
    "BaselineReranker",
    "CitationManager",
    "CitationReference",
    "CitationValidationReport",
    "CitationValidationStatus",
    "ContextBudgetReport",
    "ContextBuilderInterface",
    "ContextChunkItem",
    "ContextOrderingStrategy",
    "ExcludedChunkReason",
    "ExcludedChunkRecord",
    "GROUNDED_SYSTEM_PROMPT",
    "GroundedAnswerGenerator",
    "GroundingStatus",
    "LocalCrossEncoderReranker",
    "RAGAnswerRequest",
    "RAGAnswerResponse",
    "RAGContextBuilder",
    "RAGContextPackage",
    "RAGError",
    "RAGGenerationMetadata",
    "RAGInvalidRequestError",
    "RAGMalformedOutputError",
    "RAGQueryRequest",
    "RAGRerankingError",
    "RAGRetrievalConfig",
    "RAGRetrievalError",
    "RAGService",
    "RankedCandidate",
    "RerankerInterface",
    "RerankingReport",
    "RerankingStatus",
    "RetrieverInterface",
    "SemanticRetriever",
    "UNTRUSTED_CONTEXT_BOUNDARY_NOTICE",
    "ValidatedAnswerResult",
    "ValidatedClaim",
    "build_grounded_user_prompt",
    "build_rag_service",
    "build_reranker",
    "normalize_and_deduplicate_candidates",
]
