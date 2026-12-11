import uuid

import pytest

from app.ingestion.extractors.base import ExtractedDocument, ExtractedPage
from app.ingestion.processing.chunker import DocumentChunker
from app.ingestion.processing.metadata import build_extraction_metadata
from app.ingestion.processing.normalizer import TextNormalizer


def test_normalizer_cleans_whitespace_unicode_and_preserves_structure():
    extracted = ExtractedDocument(
        file_type="DOCX",
        page_count=None,
        pages=[
            ExtractedPage(
                page_number=1,
                text=(
                    "# Heading   One\r\n\r\n\r\n\r\n"
                    "Cafe\u0301   line   with\u200b artifacts.\x07\n\n"
                    "Col A   |   Col B\nVal 1   |   Val 2"
                ),
            )
        ],
        metadata={"title": "Spec", "storage_path": "/secret/path"},
    )

    normalizer = TextNormalizer()
    norm = normalizer.normalize(extracted)

    assert "# Heading One" in norm.normalized_text
    assert "Café line with artifacts." in norm.normalized_text
    assert "\x07" not in norm.normalized_text
    assert "\u200b" not in norm.normalized_text
    assert "\n\n\n" not in norm.normalized_text
    assert "Col A | Col B" in norm.normalized_text

    meta = build_extraction_metadata(extracted, norm)
    assert meta["word_count"] > 0
    assert meta["char_count"] == len(norm.normalized_text)
    assert "storage_path" not in meta["source"]


def test_chunker_short_long_overlap_pages_empty_and_determinism():
    chunker = DocumentChunker(chunk_size=120, chunk_overlap=30)

    # Empty input
    assert chunker.chunk("   \n\n\t  ") == []

    # Short input -> 1 chunk
    short = chunker.chunk("Short executive summary.", document_id=uuid.uuid4())
    assert len(short) == 1
    assert short[0].chunk_index == 0
    assert short[0].page_numbers == [1]

    # Multi-page long input with overlap & determinism
    doc_id = uuid.uuid4()
    extracted = ExtractedDocument(
        file_type="PDF",
        page_count=2,
        pages=[
            ExtractedPage(
                page_number=1,
                text=" ".join(f"PageOneWord{i}" for i in range(18)) + ".",
            ),
            ExtractedPage(
                page_number=2,
                text=" ".join(f"PageTwoWord{i}" for i in range(18)) + ".",
            ),
        ],
    )
    norm = TextNormalizer().normalize(extracted)

    chunks_a = chunker.chunk(
        norm.normalized_text,
        page_spans=norm.page_spans,
        document_id=doc_id,
    )
    chunks_b = chunker.chunk(
        norm.normalized_text,
        page_spans=norm.page_spans,
        document_id=doc_id,
    )

    assert len(chunks_a) >= 3
    assert [c.chunk_index for c in chunks_a] == list(range(len(chunks_a)))
    # Deterministic IDs and content hashes
    assert [(c.chunk_id, c.content_hash, c.start_char, c.end_char) for c in chunks_a] == [
        (c.chunk_id, c.content_hash, c.start_char, c.end_char) for c in chunks_b
    ]
    # Page references preserved across page 1 -> page 2
    assert 1 in chunks_a[0].page_numbers
    assert 2 in chunks_a[-1].page_numbers
    # Overlap verified: consecutive chunks share character spans
    assert chunks_a[1].start_char < chunks_a[0].end_char
    assert all(c.content.strip() != "" for c in chunks_a)


def test_chunker_rejects_invalid_overlap():
    with pytest.raises(ValueError):
        DocumentChunker(chunk_size=100, chunk_overlap=100)
