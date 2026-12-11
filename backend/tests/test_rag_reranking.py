"""Stage 4B tests for baseline ranking, local cross-encoder reranking & RAG integration."""

from __future__ import annotations

import logging
import math
import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.ai.rag import (
    BaselineReranker,
    ContextOrderingStrategy,
    LocalCrossEncoderReranker,
    RAGQueryRequest,
    RAGService,
    RerankingStatus,
    build_rag_service,
)
from app.ai.rag.interfaces import RetrieverInterface
from app.ai.search import SemanticSearchHit
from app.core.config import Settings, get_settings
from app.models.user import User
from app.core.security import hash_password


def _hit(
    *,
    doc_id: uuid.UUID,
    doc_name: str,
    chunk_index: int,
    content: str,
    score: float,
    chunk_id: uuid.UUID | None = None,
    pages: list[int] | None = None,
) -> SemanticSearchHit:
    return SemanticSearchHit(
        chunk_id=chunk_id or uuid.uuid4(),
        document_id=doc_id,
        document_name=doc_name,
        file_type="PDF",
        project_id=None,
        chunk_index=chunk_index,
        content=content,
        score=score,
        page_numbers=pages if pages is not None else [1],
        start_char=chunk_index * 100,
        end_char=chunk_index * 100 + len(content),
        token_count_estimate=max(1, len(content) // 4),
    )


def test_baseline_reranker_preservation_ties_empty_and_dedup():
    d1 = uuid.UUID("00000000-0000-0000-0000-000000000001")
    d2 = uuid.UUID("00000000-0000-0000-0000-000000000002")

    ranker = BaselineReranker(candidate_limit=10, final_limit=5, enabled=False)

    # Empty candidates
    empty_ranked, empty_report = ranker.rerank(question="q", candidates=[])
    assert empty_ranked == []
    assert empty_report.status == RerankingStatus.DISABLED
    assert empty_report.output_candidates_count == 0

    shared_id = uuid.uuid4()
    h_tie_b = _hit(doc_id=d2, doc_name="b.pdf", chunk_index=0, content="Chunk B", score=0.80)
    h_tie_a = _hit(doc_id=d1, doc_name="a.pdf", chunk_index=1, content="Chunk A", score=0.80, chunk_id=shared_id)
    h_dup_id = _hit(doc_id=d1, doc_name="a.pdf", chunk_index=1, content="Dup ID", score=0.79, chunk_id=shared_id)
    h_dup_text = _hit(doc_id=d1, doc_name="a.pdf", chunk_index=2, content="  Chunk   A ", score=0.75)
    h_top = _hit(doc_id=d1, doc_name="a.pdf", chunk_index=0, content="Top chunk", score=0.92)

    ranked, report = ranker.rerank(
        question="test",
        candidates=[h_tie_b, h_dup_text, h_top, h_dup_id, h_tie_a],
        final_limit=3,
    )
    assert [r.hit.chunk_id for r in ranked] == [h_top.chunk_id, h_tie_a.chunk_id, h_tie_b.chunk_id]
    assert [r.final_rank for r in ranked] == [1, 2, 3]
    assert all(r.rerank_score is None for r in ranked)
    assert [r.semantic_score for r in ranked] == [0.92, 0.80, 0.80]
    assert report.input_candidates_count == 5
    assert report.deduplicated_candidates_count == 3
    assert report.status == RerankingStatus.DISABLED


def test_local_cross_encoder_lazy_load_batching_scoring_and_thresholds():
    load_calls: list[str] = []
    predict_batches: list[list[tuple[str, str]]] = []

    class _FakeCrossEncoder:
        def predict(self, pairs):
            predict_batches.append(list(pairs))
            score_lookup = {
                "doc0": 1.5,
                "doc1": 9.4,
                "doc2": 4.2,
                "doc3": 4.2,  # tie with doc2 -> tie-break by original semantic score
                "doc4": -2.0,
            }
            return [score_lookup[text] for _q, text in pairs]

    def _loader(model_id: str):
        load_calls.append(model_id)
        return _FakeCrossEncoder()

    reranker = LocalCrossEncoderReranker(
        model_id="cross-encoder/ms-marco-MiniLM-L-6-v2",
        candidate_limit=5,
        final_limit=4,
        batch_size=2,
        model_loader=_loader,
    )

    # Lazy: loader NOT invoked during construction or empty input
    assert load_calls == []
    empty_res, empty_rep = reranker.rerank(question="q", candidates=[])
    assert empty_res == []
    assert empty_rep.output_candidates_count == 0
    assert load_calls == []

    doc_id = uuid.uuid4()
    hits = [
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=0, content="doc0", score=0.95),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=1, content="doc1", score=0.55),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=2, content="doc2", score=0.60),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=3, content="doc3", score=0.80),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=4, content="doc4", score=0.70),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=5, content="doc5_truncated", score=0.40),
    ]

    ranked, report = reranker.rerank(
        question="What matters?",
        candidates=hits,
        candidate_limit=5,
        final_limit=4,
        min_rerank_score=0.0,
    )

    # Loaded once, batched in [2, 2, 1], doc5 cut by candidate_limit=5 before inference
    assert load_calls == ["cross-encoder/ms-marco-MiniLM-L-6-v2"]
    assert [len(b) for b in predict_batches] == [2, 2, 1]
    assert predict_batches[0][0] == ("What matters?", "doc0")

    # doc1 (9.4) -> doc3 (4.2, sem=0.80) -> doc2 (4.2, sem=0.60) -> doc0 (1.5); doc4 (-2.0) filtered out
    assert [r.hit.content for r in ranked] == ["doc1", "doc3", "doc2", "doc0"]
    assert [r.final_rank for r in ranked] == [1, 2, 3, 4]
    assert ranked[0].semantic_score == pytest.approx(0.55)
    assert ranked[0].rerank_score == pytest.approx(9.4)
    assert ranked[0].reranking_method == "cross_encoder"
    assert ranked[0].reranking_model == "cross-encoder/ms-marco-MiniLM-L-6-v2"
    assert report.status == RerankingStatus.APPLIED
    assert report.filtered_out_count == 1
    assert report.output_candidates_count == 4

    # Second call reuses loaded model without calling _loader again
    reranker.rerank(question="Again", candidates=hits[:2])
    assert len(load_calls) == 1


def test_local_cross_encoder_fallbacks_for_unavailable_and_invalid_scores():
    doc_id = uuid.uuid4()
    hits = [
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=0, content="low sem", score=0.61),
        _hit(doc_id=doc_id, doc_name="d.pdf", chunk_index=1, content="high sem", score=0.91),
    ]

    # 1. Missing sentence-transformers / weights -> FALLBACK_UNAVAILABLE
    def _missing_loader(_model_id: str):
        raise ImportError("sentence_transformers not installed")

    unavailable = LocalCrossEncoderReranker(
        model_id="cross-encoder/ms-marco-MiniLM-L-6-v2",
        model_loader=_missing_loader,
    )
    ranked_u, rep_u = unavailable.rerank(question="q", candidates=hits, min_rerank_score=5.0)
    assert [r.hit.content for r in ranked_u] == ["high sem", "low sem"]
    assert all(r.rerank_score is None for r in ranked_u)
    assert rep_u.status == RerankingStatus.FALLBACK_UNAVAILABLE
    assert rep_u.method == "baseline_semantic_similarity"
    assert "ImportError" in (rep_u.fallback_reason or "")
    # Threshold from cross-encoder scale did NOT drop baseline hits!
    assert len(ranked_u) == 2

    # 2. Non-finite (NaN / inf), wrong length, or boolean scores -> FALLBACK_ERROR
    for bad_output in ([math.nan, 1.0], [math.inf, 2.0], [1.0], [True, False]):
        bad_model = MagicMock()
        bad_model.predict.return_value = bad_output
        bad_reranker = LocalCrossEncoderReranker(
            model_id="cross-encoder/ms-marco-MiniLM-L-6-v2",
            model_loader=lambda _m, m=bad_model: m,
        )
        ranked_e, rep_e = bad_reranker.rerank(question="q", candidates=hits)
        assert [r.hit.content for r in ranked_e] == ["high sem", "low sem"]
        assert rep_e.status == RerankingStatus.FALLBACK_ERROR
        assert all(r.rerank_score is None for r in ranked_e)


class _StubRetriever(RetrieverInterface):
    def __init__(self, hits: list[SemanticSearchHit], *, forbid_user_id: uuid.UUID | None = None) -> None:
        self.hits = hits
        self.forbid_user_id = forbid_user_id
        self.received_limits: list[int] = []

    async def retrieve(
        self,
        db: Session,
        *,
        user: User,
        question: str,
        limit: int,
        document_id=None,
        project_id=None,
        score_threshold=None,
        request_id=None,
    ):
        del db, question, document_id, score_threshold, request_id
        if self.forbid_user_id is not None and project_id == self.forbid_user_id:
            raise HTTPException(status_code=403, detail="Forbidden project filter.")
        self.received_limits.append(limit)
        return self.hits[:limit], "gemini-embedding-001", 128


@pytest.mark.anyio
async def test_rag_service_integration_reranking_citations_fallback_and_privacy(caplog):
    default_settings = Settings(
        database_url="postgresql+psycopg://raiha:pw@localhost:5432/raiha_db",
        jwt_secret_key="x" * 40,
        _env_file=None,
    )
    assert default_settings.rag_reranking_enabled is False
    # Constructing default RAGService does not load any local cross-encoder
    _ = build_rag_service(default_settings)

    user = User(
        id=uuid.uuid4(),
        full_name="RAG Tester",
        email="s4b@raiha.ai",
        hashed_password=hash_password("RaihaSecure123"),
        role="developer",
    )
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    secret_query = "CONFIDENTIAL_4B_QUERY_TEXT"
    secret_chunk = "CONFIDENTIAL_4B_CHUNK_BODY"

    h1 = _hit(
        doc_id=doc_a,
        doc_name="overview.pdf",
        chunk_index=0,
        content=f"High cosine similarity general intro {secret_chunk}.",
        score=0.94,
        pages=[1],
    )
    h2 = _hit(
        doc_id=doc_b,
        doc_name="deep_dive.pdf",
        chunk_index=3,
        content="Exact cross-encoder answer to rerank question.",
        score=0.62,
        pages=[7],
    )
    h3 = _hit(
        doc_id=doc_a,
        doc_name="overview.pdf",
        chunk_index=1,
        content="Less relevant footnote.",
        score=0.75,
        pages=[2],
    )

    retriever = _StubRetriever([h1, h3, h2])

    class _MockCrossEncoder:
        def predict(self, pairs):
            scores = []
            for _q, txt in pairs:
                if "Exact cross-encoder answer" in txt:
                    scores.append(8.9)
                elif "High cosine similarity" in txt:
                    scores.append(2.1)
                else:
                    scores.append(0.3)
            return scores

    reranker = LocalCrossEncoderReranker(
        model_id="cross-encoder/ms-marco-MiniLM-L-6-v2",
        candidate_limit=10,
        final_limit=2,
        batch_size=2,
        model_loader=lambda _m: _MockCrossEncoder(),
    )

    enabled_settings = Settings(
        database_url="postgresql+psycopg://raiha:pw@localhost:5432/raiha_db",
        jwt_secret_key="x" * 40,
        rag_reranking_enabled=True,
        rag_rerank_candidate_limit=10,
        rag_rerank_final_limit=2,
        rag_context_ordering="score_desc",
        _env_file=None,
    )
    service = RAGService(retriever=retriever, reranker=reranker, settings=enabled_settings)

    with caplog.at_level(logging.DEBUG, logger="raiha.ai.rag"):
        pkg = await service.prepare_context(
            None,  # type: ignore[arg-type]
            request=RAGQueryRequest(question=secret_query),
            user=user,
        )

    assert retriever.received_limits == [10]
    assert pkg.reranking is not None
    assert pkg.reranking.status == RerankingStatus.APPLIED
    assert pkg.reranking.input_candidates_count == 3
    assert pkg.reranking.output_candidates_count == 2

    # Reranker promoted h2 (rerank=8.9, sem=0.62) to C1 ahead of h1 (rerank=2.1, sem=0.94)
    assert [c.chunk_id for c in pkg.included_chunks] == [h2.chunk_id, h1.chunk_id]
    assert [c.citation_id for c in pkg.citations] == ["C1", "C2"]
    assert pkg.citations[0].similarity_score == pytest.approx(0.62)
    assert pkg.citations[0].rerank_score == pytest.approx(8.9)
    assert pkg.citations[0].final_rank == 1
    assert pkg.citations[0].reranking_status == RerankingStatus.APPLIED
    assert pkg.citations[1].similarity_score == pytest.approx(0.94)
    assert pkg.citations[1].rerank_score == pytest.approx(2.1)

    # Logs must NOT leak raw query or document content
    logged_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_query not in logged_text
    assert secret_chunk not in logged_text

    # Stage 4A disabled mode preserves original baseline semantic ordering
    disabled_pkg = await service.prepare_context(
        None,  # type: ignore[arg-type]
        request=RAGQueryRequest(
            question=secret_query,
            rerank_enabled=False,
            top_k=3,
            ordering=ContextOrderingStrategy.SCORE_DESC,
        ),
        user=user,
    )
    assert disabled_pkg.reranking is not None
    assert disabled_pkg.reranking.status == RerankingStatus.DISABLED
    assert [c.chunk_id for c in disabled_pkg.included_chunks] == [
        h1.chunk_id,
        h3.chunk_id,
        h2.chunk_id,
    ]
    assert all(c.rerank_score is None for c in disabled_pkg.citations)

    # Security: unauthorized filter error happens in retriever before reranker sees anything
    bad_project = uuid.uuid4()
    guarded_retriever = _StubRetriever([h1], forbid_user_id=bad_project)
    spy_reranker = MagicMock(wraps=reranker)
    guarded_service = RAGService(
        retriever=guarded_retriever, reranker=spy_reranker, settings=enabled_settings
    )
    with pytest.raises(HTTPException) as exc_info:
        await guarded_service.prepare_context(
            None,  # type: ignore[arg-type]
            request=RAGQueryRequest(question="test", project_id=bad_project),
            user=user,
        )
    assert exc_info.value.status_code == 403
    spy_reranker.rerank.assert_not_called()
