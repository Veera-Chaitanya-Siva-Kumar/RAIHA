"""Foundational Stage 4A/4B RAGService: retrieval, reranking, context assembly & citations."""

from __future__ import annotations

import logging
import time
import uuid

from sqlalchemy.orm import Session

from app.ai.core.runtime import AIRuntime
from app.ai.rag.context_builder import RAGContextBuilder
from app.ai.rag.generator import GroundedAnswerGenerator
from app.ai.rag.interfaces import (
    ContextBuilderInterface,
    RerankerInterface,
    RetrieverInterface,
)
from app.ai.rag.reranker import (
    BaselineReranker,
    LocalCrossEncoderReranker,
    build_reranker,
)
from app.ai.rag.retriever import SemanticRetriever
from app.ai.rag.schemas import (
    ContextOrderingStrategy,
    RAGAnswerRequest,
    RAGAnswerResponse,
    RAGContextPackage,
    RAGQueryRequest,
    RAGRetrievalConfig,
    RerankingStatus,
)
from app.core.config import Settings, get_settings
from app.models.user import User

logger = logging.getLogger("raiha.ai.rag.service")


class RAGService:
    """Internal RAG Core service (retrieval + optional local reranking + context assembly)."""

    def __init__(
        self,
        *,
        retriever: RetrieverInterface | None = None,
        reranker: RerankerInterface | None = None,
        context_builder: ContextBuilderInterface | None = None,
        answer_generator: GroundedAnswerGenerator | None = None,
        runtime: AIRuntime | None = None,
        settings: Settings | None = None,
    ) -> None:
        active_settings = settings or get_settings()
        self.settings = active_settings
        self.retriever = retriever or SemanticRetriever(settings=active_settings)
        self.reranker = reranker
        self.context_builder = context_builder or RAGContextBuilder()
        self.answer_generator = answer_generator or GroundedAnswerGenerator(
            runtime=runtime
        )

    def resolve_config(self, request: RAGQueryRequest) -> RAGRetrievalConfig:
        requested_top_k = (
            request.top_k
            if request.top_k is not None
            else self.settings.rag_default_top_k
        )
        effective_top_k = max(
            1, min(requested_top_k, self.settings.rag_max_retrieved_chunks, 20)
        )
        max_per_doc = (
            request.max_chunks_per_document
            if request.max_chunks_per_document is not None
            else self.settings.rag_max_chunks_per_document
        )
        max_tokens = (
            request.max_context_tokens
            if request.max_context_tokens is not None
            else self.settings.rag_max_context_tokens
        )
        min_score = (
            request.min_similarity_score
            if request.min_similarity_score is not None
            else self.settings.rag_min_similarity_score
        )
        ordering = (
            request.ordering
            if request.ordering is not None
            else ContextOrderingStrategy(self.settings.rag_context_ordering)
        )
        reranking_enabled = (
            request.rerank_enabled
            if request.rerank_enabled is not None
            else self.settings.rag_reranking_enabled
        )
        cand_limit = max(
            1,
            min(
                request.candidate_limit
                if request.candidate_limit is not None
                else self.settings.rag_rerank_candidate_limit,
                20,
            ),
        )
        final_limit = max(
            1,
            min(
                request.final_limit
                if request.final_limit is not None
                else self.settings.rag_rerank_final_limit,
                cand_limit,
                20,
            ),
        )
        min_rerank_score = (
            request.min_rerank_score
            if request.min_rerank_score is not None
            else self.settings.rag_rerank_min_score
        )
        return RAGRetrievalConfig(
            top_k=effective_top_k,
            max_chunks_per_document=max_per_doc,
            max_context_tokens=max_tokens,
            min_similarity_score=min_score,
            ordering=ordering,
            reranking_enabled=reranking_enabled,
            rerank_candidate_limit=cand_limit,
            rerank_final_limit=final_limit,
            rerank_batch_size=self.settings.rag_rerank_batch_size,
            rerank_min_score=min_rerank_score,
        )

    def _active_reranker(self, config: RAGRetrievalConfig) -> RerankerInterface:
        if not config.reranking_enabled:
            return BaselineReranker(
                candidate_limit=max(config.top_k, config.rerank_candidate_limit),
                final_limit=config.top_k,
                batch_size=config.rerank_batch_size,
                enabled=False,
                status=RerankingStatus.DISABLED,
            )
        if self.reranker is not None:
            return self.reranker
        if self.settings.rag_reranker_provider == "local":
            return LocalCrossEncoderReranker(
                model_id=self.settings.rag_reranker_model,
                candidate_limit=config.rerank_candidate_limit,
                final_limit=config.rerank_final_limit,
                batch_size=config.rerank_batch_size,
            )
        return build_reranker(self.settings)

    async def prepare_context(
        self,
        db: Session,
        *,
        request: RAGQueryRequest,
        user: User,
        request_id: str | None = None,
    ) -> RAGContextPackage:
        """Retrieve authorized PG-hydrated chunks, apply optional reranking, and build context."""
        t0 = time.perf_counter()
        config = self.resolve_config(request)
        retrieval_limit = (
            max(config.top_k, config.rerank_candidate_limit)
            if config.reranking_enabled
            else config.top_k
        )
        t_ret0 = time.perf_counter()
        hits, model, dimensions = await self.retriever.retrieve(
            db,
            user=user,
            question=request.question,
            limit=retrieval_limit,
            document_id=request.document_id,
            project_id=request.project_id,
            score_threshold=config.min_similarity_score,
            request_id=request_id,
        )
        retrieve_ms = (time.perf_counter() - t_ret0) * 1000.0

        t_rr0 = time.perf_counter()
        reranker = self._active_reranker(config)
        final_limit = (
            config.rerank_final_limit if config.reranking_enabled else config.top_k
        )
        cand_limit = (
            config.rerank_candidate_limit
            if config.reranking_enabled
            else max(config.top_k, len(hits))
        )
        ranked_candidates, reranking_report = reranker.rerank(
            question=request.question,
            candidates=hits,
            candidate_limit=cand_limit,
            final_limit=final_limit,
            min_rerank_score=config.rerank_min_score,
        )
        rerank_ms = (time.perf_counter() - t_rr0) * 1000.0

        t_ctx0 = time.perf_counter()
        package = self.context_builder.build(
            question=request.question,
            candidates=hits,
            config=config,
            model=model,
            dimensions=dimensions,
            ranked_candidates=ranked_candidates,
            reranking_report=reranking_report,
        )
        context_ms = (time.perf_counter() - t_ctx0) * 1000.0
        logger.info(
            "rag_prepare_context request_id=%s retrieve_ms=%.1f rerank_ms=%.1f context_build_ms=%.1f total_ms=%.1f candidates=%d included=%d est_tokens=%d",
            request_id,
            retrieve_ms,
            rerank_ms,
            context_ms,
            (time.perf_counter() - t0) * 1000.0,
            package.budget.retrieved_candidates_count,
            package.budget.included_chunks_count,
            package.budget.used_approximate_tokens,
        )
        return package

    async def answer_question(
        self,
        db: Session,
        *,
        request: RAGAnswerRequest,
        user: User,
        request_id: str | None = None,
    ) -> RAGAnswerResponse:
        """Execute full grounded RAG flow: retrieve -> rerank -> assemble -> generate -> validate."""
        base_id = (request_id or uuid.uuid4().hex)[:54]
        rag_query = RAGQueryRequest(
            question=request.question,
            document_id=request.document_id,
            project_id=request.project_id,
            top_k=request.retrieval_limit,
            rerank_enabled=request.rerank_enabled,
            candidate_limit=request.candidate_limit,
            final_limit=request.final_limit,
            min_similarity_score=request.min_similarity_score,
            max_context_tokens=request.max_context_tokens,
            ordering=request.ordering,
        )
        package = await self.prepare_context(
            db,
            request=rag_query,
            user=user,
            request_id=f"{base_id}-emb",
        )
        return await self.answer_generator.generate(
            db,
            context_package=package,
            user_id=user.id,
            provider=request.provider,
            model=request.model,
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
            request_id=base_id,
        )


def build_rag_service(
    settings: Settings | None = None, *, runtime: AIRuntime | None = None
) -> RAGService:
    """Construct RAGService from runtime settings."""
    return RAGService(settings=settings or get_settings(), runtime=runtime)
