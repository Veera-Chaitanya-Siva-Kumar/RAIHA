import codecs
from pathlib import Path

from app.ingestion.extractors.base import (
    BaseExtractor,
    EmptyDocumentError,
    ExtractedDocument,
    ExtractedPage,
    ExtractionLimitExceededError,
    UnsupportedEncodingError,
)


class TXTExtractor(BaseExtractor):
    """Extracts UTF-8, UTF-8-BOM, and Unicode text files with explicit encoding checks."""

    supported_file_type = "TXT"

    def extract(
        self,
        file_path: Path,
        *,
        max_pages: int = 500,
        max_chars: int = 5_000_000,
    ) -> ExtractedDocument:
        raw_bytes = file_path.read_bytes()
        if not raw_bytes:
            raise EmptyDocumentError("Text file is empty.")

        # Reject obvious binary/null-byte payloads unless UTF-16 BOM is present
        has_utf16_bom = raw_bytes.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        if not has_utf16_bom and b"\x00" in raw_bytes:
            raise UnsupportedEncodingError(
                "File contains binary null bytes and is not valid plain text."
            )

        decoded: str | None = None
        detected_encoding: str | None = None

        if raw_bytes.startswith(codecs.BOM_UTF8):
            try:
                decoded = raw_bytes.decode("utf-8-sig", errors="strict")
                detected_encoding = "utf-8-sig"
            except UnicodeDecodeError as exc:
                raise UnsupportedEncodingError(
                    "File has UTF-8 BOM but contains invalid UTF-8 sequences."
                ) from exc
        elif has_utf16_bom:
            try:
                decoded = raw_bytes.decode("utf-16", errors="strict")
                detected_encoding = "utf-16"
            except UnicodeDecodeError as exc:
                raise UnsupportedEncodingError(
                    "File has UTF-16 BOM but contains invalid UTF-16 sequences."
                ) from exc
        else:
            for enc in ("utf-8", "cp1252", "latin-1"):
                try:
                    decoded = raw_bytes.decode(enc, errors="strict")
                    detected_encoding = enc
                    break
                except UnicodeDecodeError:
                    continue

        if decoded is None:
            raise UnsupportedEncodingError(
                "Text encoding is unsupported or file contains invalid byte sequences."
            )

        # Reject cp1252/latin-1 fallback if excessive non-printable control chars appear
        printable_check = [
            ch for ch in decoded[:2000] if ord(ch) < 32 and ch not in ("\n", "\r", "\t")
        ]
        if len(printable_check) > 5:
            raise UnsupportedEncodingError(
                "File contains excessive binary control characters and cannot be parsed as text."
            )

        if not decoded.strip():
            raise EmptyDocumentError("Text file contains only whitespace.")

        if len(decoded) > max_chars:
            raise ExtractionLimitExceededError(
                f"Text file exceeds maximum extracted character limit ({max_chars})."
            )

        return ExtractedDocument(
            file_type="TXT",
            pages=[ExtractedPage(page_number=1, text=decoded, has_images=False)],
            page_count=None,
            metadata={"encoding": detected_encoding},
        )
