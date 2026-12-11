import re
import unicodedata
from dataclasses import dataclass

from app.ingestion.extractors.base import ExtractedDocument

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\ufeff]")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class PageSpan:
    """Character span [start_char, end_char) of a page inside normalized_text."""

    page_number: int
    start_char: int
    end_char: int


@dataclass(frozen=True)
class NormalizedDocument:
    normalized_text: str
    page_spans: list[PageSpan]


class TextNormalizer:
    """Normalizes extracted text while preserving headings, paragraphs, tables, and page spans."""

    @staticmethod
    def clean_text(raw: str) -> str:
        if not raw:
            return ""
        text = unicodedata.normalize("NFC", raw)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = _CONTROL_CHAR_RE.sub("", text)

        cleaned_lines: list[str] = []
        for line in text.split("\n"):
            collapsed = _MULTI_SPACE_RE.sub(" ", line).strip()
            cleaned_lines.append(collapsed)

        joined = "\n".join(cleaned_lines)
        joined = _MULTI_BLANK_RE.sub("\n\n", joined)
        return joined.strip()

    def normalize(self, extracted: ExtractedDocument) -> NormalizedDocument:
        parts: list[str] = []
        spans: list[PageSpan] = []
        cursor = 0

        for page in extracted.pages:
            cleaned = self.clean_text(page.text)
            if not cleaned:
                continue
            if parts:
                parts.append("\n\n")
                cursor += 2
            start = cursor
            parts.append(cleaned)
            cursor += len(cleaned)
            spans.append(PageSpan(page_number=page.page_number, start_char=start, end_char=cursor))

        return NormalizedDocument(
            normalized_text="".join(parts),
            page_spans=spans,
        )
