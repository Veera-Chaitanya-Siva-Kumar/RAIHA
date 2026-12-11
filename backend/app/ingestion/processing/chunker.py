import hashlib
import re
import uuid
from dataclasses import dataclass
from typing import Protocol

from app.ingestion.extractors.base import ExtractionLimitExceededError
from app.ingestion.processing.normalizer import PageSpan

_CHUNK_UUID_NAMESPACE = uuid.UUID("8f537f60-8d3a-4b47-a9e8-91d64026b001")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")


class TokenEstimator(Protocol):
    def estimate(self, text: str) -> int: ...


class DefaultTokenEstimator:
    """Fast local token count estimator without requiring external API calls."""

    def estimate(self, text: str) -> int:
        stripped = text.strip()
        if not stripped:
            return 0
        words = len(stripped.split())
        char_est = max(1, len(stripped) // 4)
        word_est = max(1, round(words * 1.3))
        return max(char_est, word_est)


@dataclass(frozen=True)
class ChunkDraft:
    chunk_id: uuid.UUID
    chunk_index: int
    content: str
    page_numbers: list[int]
    start_char: int
    end_char: int
    token_count_estimate: int
    content_hash: str


class DocumentChunker:
    """Deterministic paragraph/sentence-aware document chunker with overlap."""

    def __init__(
        self,
        *,
        chunk_size: int = 1000,
        chunk_overlap: int = 150,
        max_chunks: int = 5000,
        token_estimator: TokenEstimator | None = None,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive.")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < chunk_size.")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.max_chunks = max_chunks
        self.token_estimator = token_estimator or DefaultTokenEstimator()

    def _choose_split_end(self, text: str, start: int, max_end: int) -> int:
        if max_end >= len(text):
            return len(text)

        window = text[start:max_end]
        min_preferred = max(1, len(window) // 3)

        # 1. Paragraph break
        para_idx = window.rfind("\n\n")
        if para_idx >= min_preferred:
            return start + para_idx

        # 2. Sentence break
        sentence_matches = list(_SENTENCE_BOUNDARY_RE.finditer(window))
        for m in reversed(sentence_matches):
            if m.start() >= min_preferred:
                return start + m.start()

        # 3. Single newline
        nl_idx = window.rfind("\n")
        if nl_idx >= min_preferred:
            return start + nl_idx

        # 4. Word boundary
        space_idx = window.rfind(" ")
        if space_idx >= min_preferred:
            return start + space_idx

        return max_end

    @staticmethod
    def _pages_for_span(
        start: int, end: int, page_spans: list[PageSpan]
    ) -> list[int]:
        pages = [
            ps.page_number
            for ps in page_spans
            if ps.end_char > start and ps.start_char < end
        ]
        return pages or ([page_spans[0].page_number] if page_spans else [1])

    def chunk(
        self,
        text: str,
        *,
        page_spans: list[PageSpan] | None = None,
        document_id: uuid.UUID | None = None,
    ) -> list[ChunkDraft]:
        normalized = text.strip()
        if not normalized:
            return []

        spans = page_spans or [
            PageSpan(page_number=1, start_char=0, end_char=len(normalized))
        ]
        doc_uuid = document_id or uuid.UUID(int=0)

        drafts: list[ChunkDraft] = []
        seen_hashes: set[str] = set()
        length = len(normalized)
        cursor = 0

        while cursor < length:
            while cursor < length and normalized[cursor].isspace():
                cursor += 1
            if cursor >= length:
                break

            raw_end = min(length, cursor + self.chunk_size)
            split_end = self._choose_split_end(normalized, cursor, raw_end)

            # Trim trailing whitespace from slice bounds
            actual_end = split_end
            while actual_end > cursor and normalized[actual_end - 1].isspace():
                actual_end -= 1

            if actual_end > cursor:
                slice_text = normalized[cursor:actual_end]
                content_hash = hashlib.sha256(slice_text.encode("utf-8")).hexdigest()
                if content_hash not in seen_hashes:
                    seen_hashes.add(content_hash)
                    chunk_index = len(drafts)
                    if chunk_index >= self.max_chunks:
                        raise ExtractionLimitExceededError(
                            f"Document exceeds maximum chunk limit ({self.max_chunks})."
                        )
                    chunk_id = uuid.uuid5(
                        _CHUNK_UUID_NAMESPACE,
                        f"{doc_uuid}:{chunk_index}:{content_hash}",
                    )
                    drafts.append(
                        ChunkDraft(
                            chunk_id=chunk_id,
                            chunk_index=chunk_index,
                            content=slice_text,
                            page_numbers=self._pages_for_span(cursor, actual_end, spans),
                            start_char=cursor,
                            end_char=actual_end,
                            token_count_estimate=self.token_estimator.estimate(slice_text),
                            content_hash=content_hash,
                        )
                    )

            if split_end >= length:
                break

            next_cursor = max(cursor + 1, split_end - self.chunk_overlap)
            # Align overlap start cleanly to next word boundary when inside a word
            if next_cursor > 0 and next_cursor < length and not normalized[next_cursor - 1].isspace():
                next_space = normalized.find(" ", next_cursor, split_end)
                if next_space != -1:
                    next_cursor = next_space + 1
            cursor = next_cursor

        return drafts
