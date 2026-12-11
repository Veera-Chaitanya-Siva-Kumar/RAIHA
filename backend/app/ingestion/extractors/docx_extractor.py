from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from docx import Document as DocxDocument
from docx.document import Document as DocxDocumentType
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.ingestion.extractors.base import (
    BaseExtractor,
    EmptyDocumentError,
    ExtractedDocument,
    ExtractedPage,
    ExtractionLimitExceededError,
    MalformedDocumentError,
)


def _iter_body_blocks(doc: DocxDocumentType):
    """Iterate body paragraphs and tables in document order without duplicating table cells."""
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


class DOCXExtractor(BaseExtractor):
    """Extracts structured headings, paragraphs, tables, and safe properties from DOCX."""

    supported_file_type = "DOCX"

    def extract(
        self,
        file_path: Path,
        *,
        max_pages: int = 500,
        max_chars: int = 5_000_000,
    ) -> ExtractedDocument:
        try:
            doc = DocxDocument(str(file_path))
        except (BadZipFile, KeyError, ValueError) as exc:
            raise MalformedDocumentError("DOCX archive is malformed or corrupted.") from exc
        except Exception as exc:
            raise MalformedDocumentError("Failed to open DOCX document.") from exc

        segments: list[str] = []
        headings: list[str] = []
        table_count = 0
        total_chars = 0

        for block in _iter_body_blocks(doc):
            if isinstance(block, Paragraph):
                text = block.text.strip()
                if not text:
                    continue
                style_name = (block.style.name if block.style else "") or ""
                if style_name.lower().startswith("heading"):
                    level = style_name.split()[-1] if style_name.split()[-1].isdigit() else "1"
                    prefix = "#" * min(6, max(1, int(level)))
                    formatted = f"{prefix} {text}"
                    headings.append(text[:200])
                else:
                    formatted = text
                total_chars += len(formatted)
                if total_chars > max_chars:
                    raise ExtractionLimitExceededError(
                        f"Extracted DOCX text exceeds character limit ({max_chars})."
                    )
                segments.append(formatted)

            elif isinstance(block, Table):
                table_count += 1
                rows_text: list[str] = []
                for row in block.rows:
                    # Deduplicate merged cells within a row by tracking seen cell XML elements
                    seen_cells: set[int] = set()
                    cells: list[str] = []
                    for cell in row.cells:
                        tc_id = id(cell._tc)
                        if tc_id in seen_cells:
                            continue
                        seen_cells.add(tc_id)
                        cell_val = " ".join(cell.text.split())
                        cells.append(cell_val)
                    if any(cells):
                        rows_text.append(" | ".join(cells))
                if rows_text:
                    table_block = "\n".join(rows_text)
                    total_chars += len(table_block)
                    if total_chars > max_chars:
                        raise ExtractionLimitExceededError(
                            f"Extracted DOCX text exceeds character limit ({max_chars})."
                        )
                    segments.append(table_block)

        combined = "\n\n".join(segments).strip()
        if not combined:
            raise EmptyDocumentError("DOCX contains no extractable text or table content.")

        safe_meta: dict[str, Any] = {
            "heading_count": len(headings),
            "table_count": table_count,
        }
        if headings:
            safe_meta["headings"] = headings[:50]

        props = doc.core_properties
        if props:
            for key, attr in (
                ("title", "title"),
                ("author", "author"),
                ("subject", "subject"),
            ):
                val = getattr(props, attr, None)
                if isinstance(val, str) and val.strip():
                    safe_meta[key] = val.strip()[:300]

        return ExtractedDocument(
            file_type="DOCX",
            pages=[ExtractedPage(page_number=1, text=combined, has_images=False)],
            page_count=None,
            metadata=safe_meta,
        )
