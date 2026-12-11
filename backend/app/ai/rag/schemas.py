"""Typed Pydantic schemas for RAG retrieval configuration, reranking, context assembly & citations."""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.ai.schemas.responses import AIUsageMetrics
from app.ai.search.schemas import SemanticSearchHit


class ContextOrderingStrategy(str, Enum):
    """Deterministic strategies for ordering selected chunks in assembled context."""

    SCORE_DESC = "score_desc"
    DOCUMENT_GROUPED = "document_grouped"


class ExcludedChunkReason(str, Enum):
    """Explicit reason codes for excluding retrieved candidates from final context."""

    DUPLICATE_CHUNK = "duplicate_chunk"
    DUPLICATE_CONTENT = "duplicate_content"
    MAX_CHUNKS_PER_DOCUMENT = "max_chunks_per_document"
    CONTEXT_BUDGET_EXCEEDED = "context_budget_exceeded"


class RerankingStatus(str, Enum):
    """Explicit lifecycle status of candidate reranking (never conflates heuristic with model scores)."""

    DISABLED = "disabled"
    BASELINE = "baseline"
    APPLIED = "applied"
    FALLBACK_UNAVAILABLE = "fallback_unavailable"
    FALLBACK_ERROR = "fallback_error"


class RAGQueryRequest(BaseModel):
    """Input request accepted by RAIHA RAGService (no LLM call performed in Stage 4A/4B)."""

    question: str = Field(..., min_length=1, max_length=4000)
    document_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    max_chunks_per_document: int | None = Field(default=None, ge=1, le=20)
    max_context_tokens: int | None = Field(default=None, ge=16, le=100_000)
    min_similarity_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    ordering: ContextOrderingStrategy | None = None
    rerank_enabled: bool | None = None
    candidate_limit: int | None = Field(default=None, ge=1, le=20)
    final_limit: int | None = Field(default=None, ge=1, le=20)
    min_rerank_score: float | None = None

    @field_validator("question")
    @classmethod
    def validate_question_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Question cannot be empty or whitespace-only.")
        return stripped


class RAGRetrievalConfig(BaseModel):
    """Resolved effective configuration applied during a RAG execution."""

    top_k: int = Field(ge=1, le=20)
    max_chunks_per_document: int = Field(ge=1, le=20)
    max_context_tokens: int = Field(ge=16, le=100_000)
    min_similarity_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    ordering: ContextOrderingStrategy = ContextOrderingStrategy.DOCUMENT_GROUPED
    reranking_enabled: bool = False
    rerank_candidate_limit: int = Field(default=12, ge=1, le=20)
    rerank_final_limit: int = Field(default=6, ge=1, le=20)
    rerank_batch_size: int = Field(default=16, ge=1, le=64)
    rerank_min_score: float | None = None


class RankedCandidate(BaseModel):
    """Post-rerank candidate preserving original semantic score separately from rerank score."""

    hit: SemanticSearchHit
    semantic_score: float
    rerank_score: float | None = None
    final_rank: int
    reranking_method: str
    reranking_model: str | None = None
    reranking_status: RerankingStatus


class RerankingReport(BaseModel):
    """Observable summary of reranker behavior, limits, and fallback status."""

    enabled: bool
    status: RerankingStatus
    method: str
    model: str | None = None
    candidate_limit: int
    final_limit: int
    batch_size: int
    input_candidates_count: int
    deduplicated_candidates_count: int
    filtered_out_count: int
    output_candidates_count: int
    fallback_reason: str | None = None


class CitationReference(BaseModel):
    """Stable citation metadata mapped strictly from PostgreSQL-hydrated source chunks."""

    citation_id: str
    document_id: uuid.UUID
    document_name: str
    file_type: str
    project_id: uuid.UUID | None = None
    chunk_id: uuid.UUID
    chunk_index: int
    page_numbers: list[int] = Field(default_factory=list)
    start_char: int
    end_char: int
    similarity_score: float
    rerank_score: float | None = None
    final_rank: int | None = None
    reranking_method: str | None = None
    reranking_model: str | None = None
    reranking_status: RerankingStatus | None = None


class ContextChunkItem(BaseModel):
    """Single included source chunk with untrusted reference delimiter."""

    citation_id: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    chunk_index: int
    page_numbers: list[int] = Field(default_factory=list)
    similarity_score: float
    rerank_score: float | None = None
    final_rank: int | None = None
    approximate_token_count: int
    untrusted_source_text: str
    formatted_block: str


class ExcludedChunkRecord(BaseModel):
    """Audit record of a retrieved candidate excluded by limits or deduplication."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    similarity_score: float
    approximate_token_count: int
    reason: ExcludedChunkReason


class ContextBudgetReport(BaseModel):
    """Transparent summary of approximate token budgeting and inclusion counts."""

    max_context_tokens: int
    used_approximate_tokens: int
    token_counting_method: str = "approximate_chars_and_words"
    truncated_by_budget: bool
    retrieved_candidates_count: int
    included_chunks_count: int
    excluded_chunks_count: int


class RAGContextPackage(BaseModel):
    """Structured Stage 4A/4B output ready for future grounded answer generation."""

    question: str
    model: str
    dimensions: int
    ordering: ContextOrderingStrategy
    context_boundary_notice: str
    assembled_context: str
    included_chunks: list[ContextChunkItem]
    excluded_chunks: list[ExcludedChunkRecord]
    citations: list[CitationReference]
    citation_map: dict[str, CitationReference]
    budget: ContextBudgetReport
    reranking: RerankingReport | None = None


class CitationValidationStatus(str, Enum):
    """Post-generation verification state for model-emitted citations."""

    VALID = "valid"
    SANITIZED = "sanitized"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    MALFORMED_OUTPUT = "malformed_output"


class GroundingStatus(str, Enum):
    """Deterministic server-computed grounding state (never uses self-reported confidence as probability)."""

    GROUNDED = "grounded"
    PARTIALLY_GROUNDED = "partially_grounded"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ValidatedClaim(BaseModel):
    """Single factual claim paired strictly with verified vs. rejected citation IDs."""

    statement: str
    verified_citation_ids: list[str] = Field(default_factory=list)
    rejected_citation_ids: list[str] = Field(default_factory=list)
    supported: bool = False


class CitationValidationReport(BaseModel):
    """Audit summary of post-generation citation validation."""

    status: CitationValidationStatus
    has_issues: bool = False
    verified_citation_ids: list[str] = Field(default_factory=list)
    rejected_citation_ids: list[str] = Field(default_factory=list)
    unsupported_claims_count: int = 0
    total_claims_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    retry_attempted: bool = False


class RAGGenerationMetadata(BaseModel):
    """Normalized LLM execution metadata for grounded generation."""

    provider: str | None = None
    model: str | None = None
    logical_model: str | None = None
    request_id: str | None = None
    latency_ms: float | None = None
    finish_reason: str | None = None
    usage: AIUsageMetrics = Field(default_factory=AIUsageMetrics)


class RAGAnswerRequest(BaseModel):
    """Authenticated request payload for POST /api/v1/ai/rag/answer."""

    question: str = Field(..., min_length=1, max_length=4000)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    retrieval_limit: int | None = Field(default=None, ge=1, le=20)
    rerank_enabled: bool | None = None
    candidate_limit: int | None = Field(default=None, ge=1, le=20)
    final_limit: int | None = Field(default=None, ge=1, le=20)
    min_similarity_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    max_context_tokens: int | None = Field(default=None, ge=16, le=100_000)
    ordering: ContextOrderingStrategy | None = None
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65_536)

    @field_validator("question")
    @classmethod
    def validate_question_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Question cannot be empty or whitespace-only.")
        return stripped

    @field_validator("provider", "model", mode="before")
    @classmethod
    def normalize_optional_provider_or_model(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class RAGAnswerResponse(BaseModel):
    """Grounded RAG answer paired with PG-verified citations and validation metadata."""

    question: str
    answer: str
    insufficient_evidence: bool
    grounding_status: GroundingStatus
    model_self_reported_confidence: str | None = None
    claims: list[ValidatedClaim] = Field(default_factory=list)
    verified_citations: list[CitationReference] = Field(default_factory=list)
    validation: CitationValidationReport
    generation: RAGGenerationMetadata | None = None
    budget: ContextBudgetReport
    reranking: RerankingReport | None = None
