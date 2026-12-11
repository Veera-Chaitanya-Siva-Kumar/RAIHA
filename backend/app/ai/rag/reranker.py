"""Candidate normalization, baseline ranker, and lazy local cross-encoder reranker."""

from __future__ import annotations

import hashlib
import logging
import math
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from app.ai.rag.interfaces import RerankerInterface
from app.ai.rag.schemas import (
    RankedCandidate,
    RerankingReport,
    RerankingStatus,
)
from app.ai.search.schemas import SemanticSearchHit
from app.core.config import Settings, get_settings

logger = logging.getLogger("raiha.ai.rag.reranker")


def _normalized_digest(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def normalize_and_deduplicate_candidates(
    candidates: Sequence[SemanticSearchHit],
    *,
    candidate_limit: int,
) -> list[SemanticSearchHit]:
    """Deterministically rank, deduplicate, and bound semantic candidates before reranking."""
    if not candidates or candidate_limit <= 0:
        return []

    ordered = sorted(
        candidates,
        key=lambda h: (-h.score, str(h.document_id), h.chunk_index, str(h.chunk_id)),
    )
    seen_ids: set[uuid.UUID] = set()
    seen_digests: set[str] = set()
    unique: list[SemanticSearchHit] = []

    for hit in ordered:
        if hit.chunk_id in seen_ids:
            continue
        digest = _normalized_digest(hit.content)
        if digest in seen_digests:
            continue
        seen_ids.add(hit.chunk_id)
        seen_digests.add(digest)
        unique.append(hit)
        if len(unique) >= candidate_limit:
            break

    return unique


class BaselineReranker(RerankerInterface):
    """Deterministic baseline preserving original semantic similarity score order."""

    method_name = "baseline_semantic_similarity"

    def __init__(
        self,
        *,
        candidate_limit: int = 12,
        final_limit: int = 6,
        batch_size: int = 16,
        enabled: bool = False,
        status: RerankingStatus | None = None,
    ) -> None:
        self.candidate_limit = max(1, candidate_limit)
        self.final_limit = max(1, final_limit)
        self.batch_size = max(1, batch_size)
        self.enabled = enabled
        self.status = status or (
            RerankingStatus.BASELINE if enabled else RerankingStatus.DISABLED
        )

    def rerank(
        self,
        *,
        question: str,
        candidates: Sequence[SemanticSearchHit],
        candidate_limit: int | None = None,
        final_limit: int | None = None,
        min_rerank_score: float | None = None,
        fallback_reason: str | None = None,
        override_status: RerankingStatus | None = None,
    ) -> tuple[list[RankedCandidate], RerankingReport]:
        del question  # Baseline preserves semantic similarity ordering without text re-scoring
        del min_rerank_score  # Never apply cross-encoder thresholds to cosine similarity scores

        eff_cand_limit = max(1, candidate_limit or self.candidate_limit)
        eff_final_limit = max(1, final_limit or self.final_limit)
        deduped = normalize_and_deduplicate_candidates(
            candidates, candidate_limit=eff_cand_limit
        )
        selected = deduped[:eff_final_limit]
        active_status = override_status or self.status

        ranked = [
            RankedCandidate(
                hit=hit,
                semantic_score=hit.score,
                rerank_score=None,
                final_rank=idx,
                reranking_method=self.method_name,
                reranking_model=None,
                reranking_status=active_status,
            )
            for idx, hit in enumerate(selected, start=1)
        ]
        report = RerankingReport(
            enabled=self.enabled,
            status=active_status,
            method=self.method_name,
            model=None,
            candidate_limit=eff_cand_limit,
            final_limit=eff_final_limit,
            batch_size=self.batch_size,
            input_candidates_count=len(candidates),
            deduplicated_candidates_count=len(deduped),
            filtered_out_count=0,
            output_candidates_count=len(ranked),
            fallback_reason=fallback_reason,
        )
        return ranked, report


def _default_cross_encoder_loader(model_id: str) -> Any:
    """Lazily import optional sentence-transformers CrossEncoder only on demand."""
    from sentence_transformers import CrossEncoder  # type: ignore[import-not-found]

    return CrossEncoder(model_id)


class LocalCrossEncoderReranker(RerankerInterface):
    """Optional, lazy-loaded local cross-encoder reranker with deterministic baseline fallback."""

    method_name = "cross_encoder"

    def __init__(
        self,
        *,
        model_id: str = "cross-encoder/ms-marco-MiniLM-L-6-v2",
        candidate_limit: int = 12,
        final_limit: int = 6,
        batch_size: int = 16,
        model_loader: Callable[[str], Any] | None = None,
    ) -> None:
        self.model_id = model_id.strip()
        self.candidate_limit = max(1, candidate_limit)
        self.final_limit = max(1, final_limit)
        self.batch_size = max(1, batch_size)
        self._model_loader = model_loader or _default_cross_encoder_loader
        self._model: Any = None
        self._baseline = BaselineReranker(
            candidate_limit=self.candidate_limit,
            final_limit=self.final_limit,
            batch_size=self.batch_size,
            enabled=True,
        )

    def _get_or_load_model(self) -> Any:
        if self._model is not None:
            return self._model
        if not self.model_id:
            raise ImportError("RAG_RERANKER_MODEL is not configured.")
        loaded = self._model_loader(self.model_id)
        if loaded is None:
            raise ImportError(f"Cross-encoder model '{self.model_id}' could not be loaded.")
        self._model = loaded
        return self._model

    @staticmethod
    def _validate_batch_scores(
        raw_scores: Any, *, expected_count: int
    ) -> list[float]:
        if raw_scores is None:
            raise ValueError("Reranker returned None instead of score list.")
        items = list(raw_scores)
        if len(items) != expected_count:
            raise ValueError(
                f"Reranker returned {len(items)} scores for {expected_count} candidates."
            )
        clean: list[float] = []
        for val in items:
            # Handle numpy scalars or Python floats while rejecting booleans & NaN/inf
            if isinstance(val, bool):
                raise ValueError("Reranker score cannot be boolean.")
            try:
                fval = float(val)
            except (TypeError, ValueError) as exc:
                raise ValueError("Reranker score must be numeric.") from exc
            if not math.isfinite(fval):
                raise ValueError("Reranker returned non-finite score.")
            clean.append(fval)
        return clean

    def rerank(
        self,
        *,
        question: str,
        candidates: Sequence[SemanticSearchHit],
        candidate_limit: int | None = None,
        final_limit: int | None = None,
        min_rerank_score: float | None = None,
    ) -> tuple[list[RankedCandidate], RerankingReport]:
        eff_cand_limit = max(1, candidate_limit or self.candidate_limit)
        eff_final_limit = max(1, final_limit or self.final_limit)

        deduped = normalize_and_deduplicate_candidates(
            candidates, candidate_limit=eff_cand_limit
        )
        if not deduped:
            return [], RerankingReport(
                enabled=True,
                status=RerankingStatus.APPLIED,
                method=self.method_name,
                model=self.model_id or None,
                candidate_limit=eff_cand_limit,
                final_limit=eff_final_limit,
                batch_size=self.batch_size,
                input_candidates_count=len(candidates),
                deduplicated_candidates_count=0,
                filtered_out_count=0,
                output_candidates_count=0,
            )

        try:
            model = self._get_or_load_model()
        except (ImportError, ModuleNotFoundError, OSError, FileNotFoundError) as exc:
            logger.info(
                "Cross-encoder unavailable (model=%s, error=%s); using baseline ranking.",
                self.model_id,
                type(exc).__name__,
            )
            return self._baseline.rerank(
                question=question,
                candidates=candidates,
                candidate_limit=eff_cand_limit,
                final_limit=eff_final_limit,
                override_status=RerankingStatus.FALLBACK_UNAVAILABLE,
                fallback_reason=f"Cross-encoder unavailable ({type(exc).__name__}).",
            )
        except Exception as exc:
            logger.warning(
                "Cross-encoder failed to load (model=%s, error=%s); falling back to baseline.",
                self.model_id,
                type(exc).__name__,
            )
            return self._baseline.rerank(
                question=question,
                candidates=candidates,
                candidate_limit=eff_cand_limit,
                final_limit=eff_final_limit,
                override_status=RerankingStatus.FALLBACK_ERROR,
                fallback_reason=f"Cross-encoder load failed ({type(exc).__name__}).",
            )

        all_scores: list[float] = []
        try:
            for offset in range(0, len(deduped), self.batch_size):
                batch = deduped[offset : offset + self.batch_size]
                pairs = [(question, hit.content) for hit in batch]
                raw_scores = model.predict(pairs)
                batch_scores = self._validate_batch_scores(
                    raw_scores, expected_count=len(batch)
                )
                all_scores.extend(batch_scores)
        except Exception as exc:
            logger.warning(
                "Cross-encoder inference error (model=%s, error=%s); falling back to baseline.",
                self.model_id,
                type(exc).__name__,
            )
            return self._baseline.rerank(
                question=question,
                candidates=candidates,
                candidate_limit=eff_cand_limit,
                final_limit=eff_final_limit,
                override_status=RerankingStatus.FALLBACK_ERROR,
                fallback_reason=f"Cross-encoder inference failed ({type(exc).__name__}).",
            )

        scored_pairs = sorted(
            zip(deduped, all_scores, strict=True),
            key=lambda pair: (
                -pair[1],
                -pair[0].score,
                str(pair[0].document_id),
                pair[0].chunk_index,
                str(pair[0].chunk_id),
            ),
        )

        filtered_out_count = 0
        if min_rerank_score is not None:
            kept: list[tuple[SemanticSearchHit, float]] = []
            for hit, r_score in scored_pairs:
                if r_score >= min_rerank_score:
                    kept.append((hit, r_score))
                else:
                    filtered_out_count += 1
            scored_pairs = kept

        final_pairs = scored_pairs[:eff_final_limit]
        ranked = [
            RankedCandidate(
                hit=hit,
                semantic_score=hit.score,
                rerank_score=r_score,
                final_rank=idx,
                reranking_method=self.method_name,
                reranking_model=self.model_id,
                reranking_status=RerankingStatus.APPLIED,
            )
            for idx, (hit, r_score) in enumerate(final_pairs, start=1)
        ]
        report = RerankingReport(
            enabled=True,
            status=RerankingStatus.APPLIED,
            method=self.method_name,
            model=self.model_id,
            candidate_limit=eff_cand_limit,
            final_limit=eff_final_limit,
            batch_size=self.batch_size,
            input_candidates_count=len(candidates),
            deduplicated_candidates_count=len(deduped),
            filtered_out_count=filtered_out_count,
            output_candidates_count=len(ranked),
        )
        logger.debug(
            "Cross-encoder reranking applied (model=%s, candidates=%d, output=%d)",
            self.model_id,
            len(deduped),
            len(ranked),
        )
        return ranked, report


def build_reranker(settings: Settings | None = None) -> RerankerInterface:
    """Construct configured reranker without importing heavy ML dependencies at startup."""
    active_settings = settings or get_settings()
    if (
        active_settings.rag_reranking_enabled
        and active_settings.rag_reranker_provider == "local"
    ):
        return LocalCrossEncoderReranker(
            model_id=active_settings.rag_reranker_model,
            candidate_limit=active_settings.rag_rerank_candidate_limit,
            final_limit=active_settings.rag_rerank_final_limit,
            batch_size=active_settings.rag_rerank_batch_size,
        )
    return BaselineReranker(
        candidate_limit=active_settings.rag_rerank_candidate_limit,
        final_limit=active_settings.rag_rerank_final_limit,
        batch_size=active_settings.rag_rerank_batch_size,
        enabled=active_settings.rag_reranking_enabled,
        status=(
            RerankingStatus.BASELINE
            if active_settings.rag_reranking_enabled
            else RerankingStatus.DISABLED
        ),
    )
