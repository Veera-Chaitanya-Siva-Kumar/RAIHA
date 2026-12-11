from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ExtractionError(Exception):
    """Base error raised when a document cannot be extracted."""

    error_code: str = "EXTRACTION_FAILED"
    is_permanent: bool = True

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if error_code:
            self.error_code = error_code


class MalformedDocumentError(ExtractionError):
    error_code = "MALFORMED_DOCUMENT"
    is_permanent = True


class EncryptedDocumentError(ExtractionError):
    error_code = "ENCRYPTED_DOCUMENT"
    is_permanent = True


class OCRRequiredError(ExtractionError):
    error_code = "REQUIRES_OCR"
    is_permanent = True


class EmptyDocumentError(ExtractionError):
    error_code = "EMPTY_EXTRACTION"
    is_permanent = True


class ExtractionLimitExceededError(ExtractionError):
    error_code = "EXTRACTION_LIMIT_EXCEEDED"
    is_permanent = True


class UnsupportedEncodingError(ExtractionError):
    error_code = "UNSUPPORTED_ENCODING"
    is_permanent = True


@dataclass(frozen=True)
class ExtractedPage:
    """Single extracted unit (1-based page for PDF, section/body for DOCX/TXT)."""

    page_number: int
    text: str
    has_images: bool = False


@dataclass
class ExtractedDocument:
    """Normalized extractor output before cleaning and chunking."""

    file_type: str
    pages: list[ExtractedPage]
    page_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def combined_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.text.strip())


class BaseExtractor(ABC):
    """Format-independent extractor contract."""

    supported_file_type: str

    @abstractmethod
    def extract(
        self,
        file_path: Path,
        *,
        max_pages: int = 500,
        max_chars: int = 5_000_000,
    ) -> ExtractedDocument:
        """Extract raw text, page boundaries, and safe metadata from file_path."""
