"""Abstract interfaces for RAIHA's RAG retrieval, reranking, and context assembly."""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.ai.rag.schemas import (
    RAGContextPackage,
    RAGRetrievalConfig,
    RankedCandidate,
    RerankingReport,
)
from app.ai.search.schemas import SemanticSearchHit
from app.models.user import User


class RetrieverInterface(ABC):
    """Contract for tenant-isolated retrieval backends feeding the RAG pipeline."""

    @abstractmethod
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
        """Return (hydrated_hits, active_model, active_dimensions)."""


class RerankerInterface(ABC):
    """Contract for candidate rerankers operating strictly on PG-hydrated chunks."""

    @abstractmethod
    def rerank(
        self,
        *,
        question: str,
        candidates: Sequence[SemanticSearchHit],
        candidate_limit: int | None = None,
        final_limit: int | None = None,
        min_rerank_score: float | None = None,
    ) -> tuple[list[RankedCandidate], RerankingReport]:
        """Score, rank, filter, and bound candidates cleanly without mutating hit.score."""


class ContextBuilderInterface(ABC):
    """Contract for deterministic context assembly and citation assignment."""

    @abstractmethod
    def build(
        self,
        *,
        question: str,
        candidates: Sequence[SemanticSearchHit],
        config: RAGRetrievalConfig,
        model: str,
        dimensions: int,
        ranked_candidates: Sequence[RankedCandidate] | None = None,
        reranking_report: RerankingReport | None = None,
    ) -> RAGContextPackage:
        """Assemble bounded context and stable citations from retrieved/reranked hits."""
