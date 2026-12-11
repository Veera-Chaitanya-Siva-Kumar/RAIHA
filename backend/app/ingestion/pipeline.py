from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.ingestion.extractors.base import (
    BaseExtractor,
    EmptyDocumentError,
    ExtractionError,
)
from app.ingestion.extractors.docx_extractor import DOCXExtractor
from app.ingestion.extractors.pdf_extractor import PDFExtractor
from app.ingestion.extractors.txt_extractor import TXTExtractor
from app.ingestion.processing.chunker import ChunkDraft, DocumentChunker
from app.ingestion.processing.metadata import build_extraction_metadata
from app.ingestion.processing.normalizer import TextNormalizer
from app.models.document import Document
from app.models.ingestion import DocumentChunk, DocumentExtraction
from app.services.storage_service import LocalStorageBackend, StorageBackend

EXTRACTABLE_FILE_TYPES = {"PDF", "DOCX", "TXT"}


@dataclass(frozen=True)
class PipelineResult:
    extraction: DocumentExtraction
    chunks_count: int
    page_count: int | None


class IngestionPipeline:
    """Executes extraction, normalization, metadata build, chunking, and idempotent DB write."""

    def __init__(
        self,
        *,
        storage: StorageBackend | None = None,
        extractors: dict[str, BaseExtractor] | None = None,
        normalizer: TextNormalizer | None = None,
        chunker: DocumentChunker | None = None,
    ) -> None:
        settings = get_settings()
        self.storage = storage or LocalStorageBackend(settings.resolved_storage_path)
        self.extractors: dict[str, BaseExtractor] = extractors or {
            "PDF": PDFExtractor(),
            "DOCX": DOCXExtractor(),
            "TXT": TXTExtractor(),
        }
        self.normalizer = normalizer or TextNormalizer()
        self.chunker = chunker or DocumentChunker(
            chunk_size=settings.ingestion_chunk_size,
            chunk_overlap=settings.ingestion_chunk_overlap,
            max_chunks=settings.ingestion_max_chunks_per_document,
        )
        self.max_pages = settings.ingestion_max_pdf_pages
        self.max_chars = settings.ingestion_max_extracted_chars

    def supports(self, file_type: str) -> bool:
        return file_type.upper() in self.extractors

    def run(self, db: Session, document: Document) -> PipelineResult:
        extractor = self.extractors.get(document.file_type.upper())
        if extractor is None:
            raise ExtractionError(
                f"Document format '{document.file_type}' is not supported by the ingestion pipeline.",
                error_code="UNSUPPORTED_FORMAT",
            )

        file_path = self.storage.open_path(document.storage_path)
        extracted = extractor.extract(
            file_path,
            max_pages=self.max_pages,
            max_chars=self.max_chars,
        )

        normalized = self.normalizer.normalize(extracted)
        if not normalized.normalized_text.strip():
            raise EmptyDocumentError("Normalized document contains no text.")

        meta: dict[str, Any] = build_extraction_metadata(extracted, normalized)
        chunks: list[ChunkDraft] = self.chunker.chunk(
            normalized.normalized_text,
            page_spans=normalized.page_spans,
            document_id=document.id,
        )
        if not chunks:
            raise EmptyDocumentError("Document produced zero valid chunks.")

        # Idempotent replacement inside the caller's DB transaction
        db.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document.id)
        )
        db.execute(
            delete(DocumentExtraction).where(
                DocumentExtraction.document_id == document.id
            )
        )
        db.flush()

        extraction_row = DocumentExtraction(
            document_id=document.id,
            user_id=document.owner_id,
            project_id=document.project_id,
            normalized_text=normalized.normalized_text,
            page_count=extracted.page_count,
            word_count=meta["word_count"],
            char_count=meta["char_count"],
            source_metadata=meta,
        )
        db.add(extraction_row)

        chunk_rows = [
            DocumentChunk(
                id=draft.chunk_id,
                document_id=document.id,
                user_id=document.owner_id,
                project_id=document.project_id,
                chunk_index=draft.chunk_index,
                content=draft.content,
                page_numbers=draft.page_numbers,
                start_char=draft.start_char,
                end_char=draft.end_char,
                token_count_estimate=draft.token_count_estimate,
                content_hash=draft.content_hash,
            )
            for draft in chunks
        ]
        db.add_all(chunk_rows)
        # Replacement chunks invalidate prior embedding sync until re-indexed
        document.embedding_status = "pending"
        document.embedded_at = None
        document.embedding_error_code = None
        db.flush()

        return PipelineResult(
            extraction=extraction_row,
            chunks_count=len(chunk_rows),
            page_count=extracted.page_count,
        )
