from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ingestion.extractors.base import (
    BaseExtractor,
    EmptyDocumentError,
    EncryptedDocumentError,
    ExtractedDocument,
    ExtractedPage,
    ExtractionLimitExceededError,
    MalformedDocumentError,
    OCRRequiredError,
)


class PDFExtractor(BaseExtractor):
    """Extracts page-level text, total page count, and safe metadata from PDF files."""

    supported_file_type = "PDF"

    def extract(
        self,
        file_path: Path,
        *,
        max_pages: int = 500,
        max_chars: int = 5_000_000,
    ) -> ExtractedDocument:
        try:
            reader = PdfReader(str(file_path), strict=False)
        except PdfReadError as exc:
            raise MalformedDocumentError("PDF file is malformed or unreadable.") from exc
        except Exception as exc:
            raise MalformedDocumentError("Failed to open PDF document.") from exc

        if reader.is_encrypted:
            raise EncryptedDocumentError(
                "PDF is password-protected or encrypted and cannot be extracted."
            )

        try:
            total_pages = len(reader.pages)
        except Exception as exc:
            raise MalformedDocumentError("PDF page structure is invalid.") from exc

        if total_pages == 0:
            raise EmptyDocumentError("PDF contains zero pages.")

        if total_pages > max_pages:
            raise ExtractionLimitExceededError(
                f"PDF exceeds maximum supported page limit ({max_pages} pages)."
            )

        pages: list[ExtractedPage] = []
        total_chars = 0
        any_images = False

        for idx, page in enumerate(reader.pages, start=1):
            try:
                raw_text = page.extract_text() or ""
            except Exception as exc:
                raise MalformedDocumentError(
                    f"Failed extracting text from PDF page {idx}."
                ) from exc

            has_images = False
            try:
                has_images = len(getattr(page, "images", []) or []) > 0
            except Exception:
                has_images = False
            if has_images:
                any_images = True

            total_chars += len(raw_text)
            if total_chars > max_chars:
                raise ExtractionLimitExceededError(
                    f"Extracted PDF text exceeds character limit ({max_chars})."
                )

            pages.append(
                ExtractedPage(
                    page_number=idx,
                    text=raw_text,
                    has_images=has_images,
                )
            )

        non_empty_text = any(p.text.strip() for p in pages)
        if not non_empty_text:
            if any_images:
                raise OCRRequiredError(
                    "PDF contains scanned images with no extractable text; OCR is required."
                )
            raise EmptyDocumentError("PDF contains no extractable text.")

        safe_meta: dict[str, Any] = {"total_pages": total_pages}
        raw_meta = reader.metadata
        if raw_meta:
            for key, attr in (
                ("title", "title"),
                ("author", "author"),
                ("subject", "subject"),
                ("creator", "creator"),
            ):
                val = getattr(raw_meta, attr, None)
                if isinstance(val, str) and val.strip():
                    safe_meta[key] = val.strip()[:300]

        return ExtractedDocument(
            file_type="PDF",
            pages=pages,
            page_count=total_pages,
            metadata=safe_meta,
        )
