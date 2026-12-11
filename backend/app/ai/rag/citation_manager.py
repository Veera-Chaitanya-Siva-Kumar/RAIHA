"""Citation assignment mapping stable citation IDs to PG-hydrated chunks."""

from __future__ import annotations

from collections.abc import Sequence

from app.ai.rag.schemas import CitationReference, RankedCandidate
from app.ai.search.schemas import SemanticSearchHit


class CitationManager:
    """Assigns sequential citation references exclusively to final included chunks."""

    @staticmethod
    def assign_citations(
        included_items: Sequence[SemanticSearchHit | RankedCandidate],
    ) -> tuple[list[CitationReference], dict[str, CitationReference]]:
        citations: list[CitationReference] = []
        citation_map: dict[str, CitationReference] = {}

        for idx, item in enumerate(included_items, start=1):
            cid = f"C{idx}"
            if isinstance(item, RankedCandidate):
                hit = item.hit
                rerank_score = item.rerank_score
                final_rank = item.final_rank
                reranking_method = item.reranking_method
                reranking_model = item.reranking_model
                reranking_status = item.reranking_status
            else:
                hit = item
                rerank_score = None
                final_rank = None
                reranking_method = None
                reranking_model = None
                reranking_status = None

            ref = CitationReference(
                citation_id=cid,
                document_id=hit.document_id,
                document_name=hit.document_name,
                file_type=hit.file_type,
                project_id=hit.project_id,
                chunk_id=hit.chunk_id,
                chunk_index=hit.chunk_index,
                page_numbers=list(hit.page_numbers or []),
                start_char=hit.start_char,
                end_char=hit.end_char,
                similarity_score=hit.score,
                rerank_score=rerank_score,
                final_rank=final_rank,
                reranking_method=reranking_method,
                reranking_model=reranking_model,
                reranking_status=reranking_status,
            )
            citations.append(ref)
            citation_map[cid] = ref

        return citations, citation_map
