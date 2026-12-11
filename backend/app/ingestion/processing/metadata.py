from typing import Any

from app.ingestion.extractors.base import ExtractedDocument
from app.ingestion.processing.normalizer import NormalizedDocument

_FORBIDDEN_META_KEYS = {"path", "storage_path", "filepath", "file_path"}


def build_extraction_metadata(
    extracted: ExtractedDocument,
    normalized: NormalizedDocument,
) -> dict[str, Any]:
    """Assemble safe, non-sensitive document extraction metadata."""
    safe_source: dict[str, Any] = {}
    for key, value in (extracted.metadata or {}).items():
        if key.lower() in _FORBIDDEN_META_KEYS:
            continue
        safe_source[key] = value

    text = normalized.normalized_text
    word_count = len(text.split()) if text else 0
    char_count = len(text)

    return {
        "file_type": extracted.file_type,
        "page_count": extracted.page_count,
        "non_empty_pages": len(normalized.page_spans),
        "word_count": word_count,
        "char_count": char_count,
        "source": safe_source,
    }
