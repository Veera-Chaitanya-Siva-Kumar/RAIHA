"""Structured Markdown-to-PDF and Markdown-to-DOCX export builders."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any, Literal

from docx import Document as DocxDocument
from docx.shared import Inches, Pt, RGBColor
from fastapi import HTTPException, status
from fpdf import FPDF
from fpdf.fonts import FontFace

from app.models.report import Report

_UNSAFE_FILENAME_CHARS = re.compile(r'[^A-Za-z0-9._\- ]+')
_ORDERED_LIST_RE = re.compile(r"^(\d+)[.)]\s+(.*)$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_HR_RE = re.compile(r"^(\-{3,}|\*{3,}|_{3,})$")
_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_INLINE_TOKEN_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)")

_UNICODE_TO_LATIN1_MAP = str.maketrans(
    {
        "\u2014": "--",  # em dash
        "\u2013": "-",   # en dash
        "\u2018": "'",   # left single quote
        "\u2019": "'",   # right single quote
        "\u201c": '"',   # left double quote
        "\u201d": '"',   # right double quote
        "\u2022": "*",   # bullet
        "\u2026": "...", # ellipsis
        "\u2192": "->",  # right arrow
        "\u2190": "<-",  # left arrow
        "\u2194": "<->",
        "\u2264": "<=",
        "\u2265": ">=",
        "\u2260": "!=",
        "\u00d7": "x",
        "\u00f7": "/",
        "\u00a0": " ",
        "\u200b": "",
    }
)


def _safe_pdf_text(text: str) -> str:
    """Normalize arbitrary Unicode text cleanly into Latin-1 for core PDF fonts."""
    normalized = text.translate(_UNICODE_TO_LATIN1_MAP)
    return normalized.encode("latin-1", errors="replace").decode("latin-1")


def build_safe_export_filename(title: str, extension: Literal["pdf", "docx"]) -> str:
    cleaned = _UNSAFE_FILENAME_CHARS.sub("-", title.strip())
    cleaned = re.sub(r"[\s\-]+", "-", cleaned).strip("-.")
    if not cleaned:
        cleaned = "raiha-report"
    if len(cleaned) > 76:
        cleaned = cleaned[:76].rstrip("-.")
    return f"{cleaned}.{extension}"


@dataclass
class _MarkdownBlock:
    kind: Literal[
        "heading",
        "paragraph",
        "bullet_list",
        "ordered_list",
        "table",
        "code",
        "blockquote",
        "hr",
    ]
    text: str = ""
    level: int = 1
    items: list[str] | None = None
    headers: list[str] | None = None
    rows: list[list[str]] | None = None


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_separator(line: str) -> bool:
    cells = _split_table_row(line)
    if not cells:
        return False
    return all(bool(re.match(r"^:?-{2,}:?$", cell)) for cell in cells)


def parse_markdown_blocks(markdown_text: str) -> list[_MarkdownBlock]:
    lines = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[_MarkdownBlock] = []
    i = 0
    total = len(lines)

    while i < total:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < total and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < total:
                i += 1
            blocks.append(_MarkdownBlock(kind="code", text="\n".join(code_lines)))
            continue

        # Horizontal rule
        if _HR_RE.match(stripped):
            blocks.append(_MarkdownBlock(kind="hr"))
            i += 1
            continue

        # Heading
        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            blocks.append(
                _MarkdownBlock(
                    kind="heading",
                    level=level,
                    text=heading_match.group(2).strip(),
                )
            )
            i += 1
            continue

        # Table (header + separator + rows)
        if (
            "|" in stripped
            and i + 1 < total
            and "|" in lines[i + 1]
            and _is_table_separator(lines[i + 1])
        ):
            headers = _split_table_row(raw)
            i += 2
            rows: list[list[str]] = []
            while i < total and "|" in lines[i] and lines[i].strip():
                row_cells = _split_table_row(lines[i])
                while len(row_cells) < len(headers):
                    row_cells.append("")
                rows.append(row_cells[: len(headers)])
                i += 1
            blocks.append(_MarkdownBlock(kind="table", headers=headers, rows=rows))
            continue

        # Bullet list
        if stripped.startswith("- ") or stripped.startswith("* "):
            items: list[str] = []
            while i < total:
                s = lines[i].strip()
                if s.startswith("- ") or s.startswith("* "):
                    items.append(s[2:].strip())
                    i += 1
                else:
                    break
            blocks.append(_MarkdownBlock(kind="bullet_list", items=items))
            continue

        # Ordered list
        if _ORDERED_LIST_RE.match(stripped):
            items = []
            while i < total:
                m = _ORDERED_LIST_RE.match(lines[i].strip())
                if m:
                    items.append(m.group(2).strip())
                    i += 1
                else:
                    break
            blocks.append(_MarkdownBlock(kind="ordered_list", items=items))
            continue

        # Blockquote
        if stripped.startswith(">"):
            quote_lines: list[str] = []
            while i < total and lines[i].strip().startswith(">"):
                quote_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            blocks.append(_MarkdownBlock(kind="blockquote", text=" ".join(quote_lines)))
            continue

        # Paragraph
        para_lines: list[str] = [stripped]
        i += 1
        while i < total:
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith("#")
                or nxt.startswith("```")
                or nxt.startswith("- ")
                or nxt.startswith("* ")
                or nxt.startswith(">")
                or _HR_RE.match(nxt)
                or _ORDERED_LIST_RE.match(nxt)
                or ("|" in nxt and i + 1 < total and _is_table_separator(lines[i + 1]))
            ):
                break
            para_lines.append(nxt)
            i += 1
        blocks.append(_MarkdownBlock(kind="paragraph", text=" ".join(para_lines)))

    return blocks


def _strip_markdown_inline_for_plain(text: str) -> str:
    without_links = _INLINE_LINK_RE.sub(r"\1", text)
    return re.sub(r"\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*", r"\1\2\3", without_links)


def _add_formatted_runs_docx(paragraph: Any, text: str) -> None:
    cleaned = _INLINE_LINK_RE.sub(r"\1 (\2)", text)
    pos = 0
    for match in _INLINE_TOKEN_RE.finditer(cleaned):
        if match.start() > pos:
            paragraph.add_run(cleaned[pos : match.start()])
        token = match.group(0)
        if token.startswith("**") and token.endswith("**"):
            run = paragraph.add_run(token[2:-2])
            run.bold = True
        elif token.startswith("`") and token.endswith("`"):
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Courier New"
        elif token.startswith("*") and token.endswith("*"):
            run = paragraph.add_run(token[1:-1])
            run.italic = True
        pos = match.end()
    if pos < len(cleaned):
        paragraph.add_run(cleaned[pos:])


def _validate_exportable_report(report: Report) -> str:
    if report.status == "generating":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Report is still generating. Please wait until generation completes.",
        )
    content = (report.content_markdown or "").strip()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Report has no content available to export.",
        )
    return content


def export_report_to_docx(
    report: Report,
    *,
    category_label: str,
    project_name: str | None = None,
    document_name: str | None = None,
    document_names: list[str] | None = None,
) -> bytes:
    content = _validate_exportable_report(report)
    doc = DocxDocument()

    doc.add_heading(report.title, level=0)

    resolved_doc_names = document_names or ([document_name] if document_name else [])
    meta_parts = [
        f"Category: {category_label}",
        f"Status: {report.status.capitalize()}",
    ]
    if project_name:
        meta_parts.append(f"Project: {project_name}")
    if len(resolved_doc_names) == 1:
        meta_parts.append(f"Source Document: {resolved_doc_names[0]}")
    elif len(resolved_doc_names) > 1:
        meta_parts.append(f"Source Documents: {', '.join(resolved_doc_names)}")
    if report.used_rag:
        meta_parts.append(f"Grounding: {report.grounding_status or 'grounded'}")
    ts = report.generated_at or report.created_at
    if ts is not None:
        meta_parts.append(f"Generated: {ts.strftime('%Y-%m-%d %H:%M UTC')}")

    meta_p = doc.add_paragraph()
    meta_run = meta_p.add_run(" | ".join(meta_parts))
    meta_run.font.size = Pt(9.5)
    meta_run.font.color.rgb = RGBColor(100, 110, 120)

    blocks = parse_markdown_blocks(content)
    for block in blocks:
        if block.kind == "heading":
            doc.add_heading(
                _strip_markdown_inline_for_plain(block.text),
                level=min(max(block.level, 1), 4),
            )
        elif block.kind == "paragraph":
            p = doc.add_paragraph()
            _add_formatted_runs_docx(p, block.text)
        elif block.kind == "bullet_list" and block.items:
            for item in block.items:
                p = doc.add_paragraph(style="List Bullet")
                _add_formatted_runs_docx(p, item)
        elif block.kind == "ordered_list" and block.items:
            for item in block.items:
                p = doc.add_paragraph(style="List Number")
                _add_formatted_runs_docx(p, item)
        elif block.kind == "blockquote":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.35)
            run = p.add_run(_strip_markdown_inline_for_plain(block.text))
            run.italic = True
            run.font.color.rgb = RGBColor(90, 95, 105)
        elif block.kind == "code":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.25)
            run = p.add_run(block.text)
            run.font.name = "Courier New"
            run.font.size = Pt(9)
        elif block.kind == "table" and block.headers:
            num_cols = len(block.headers)
            table = doc.add_table(rows=1, cols=num_cols)
            table.style = "Table Grid"
            hdr_cells = table.rows[0].cells
            for idx, header_text in enumerate(block.headers):
                hdr_cells[idx].text = ""
                run = hdr_cells[idx].paragraphs[0].add_run(
                    _strip_markdown_inline_for_plain(header_text)
                )
                run.bold = True
            for row_values in block.rows or []:
                row_cells = table.add_row().cells
                for idx, val in enumerate(row_values):
                    row_cells[idx].text = _strip_markdown_inline_for_plain(val)
            doc.add_paragraph()
        elif block.kind == "hr":
            doc.add_paragraph("---")

    if report.citations:
        doc.add_heading("Source References & Citations", level=2)
        for cit in report.citations:
            cid = cit.get("citation_id", "Ref")
            doc_name = cit.get("document_name", "Document")
            chunk_idx = cit.get("chunk_index", 0)
            pages = cit.get("page_numbers") or []
            page_info = f", pages {pages}" if pages else ""
            p = doc.add_paragraph(style="List Bullet")
            p.add_run(f"[{cid}] {doc_name} (chunk {chunk_idx}{page_info})")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class _ReportPDF(FPDF):
    def footer(self) -> None:
        self.set_y(-13)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 125, 132)
        self.cell(0, 8, f"RAIHA Enterprise Report  |  Page {self.page_no()}", align="C")


def export_report_to_pdf(
    report: Report,
    *,
    category_label: str,
    project_name: str | None = None,
    document_name: str | None = None,
    document_names: list[str] | None = None,
) -> bytes:
    content = _validate_exportable_report(report)
    pdf = _ReportPDF()
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(16, 16, 16)
    pdf.add_page()

    # Title
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(20, 24, 30)
    pdf.multi_cell(pdf.epw, 9, _safe_pdf_text(report.title))

    # Metadata bar
    resolved_doc_names = document_names or ([document_name] if document_name else [])
    meta_parts = [f"Category: {category_label}", f"Status: {report.status.capitalize()}"]
    if project_name:
        meta_parts.append(f"Project: {project_name}")
    if len(resolved_doc_names) == 1:
        meta_parts.append(f"Document: {resolved_doc_names[0]}")
    elif len(resolved_doc_names) > 1:
        meta_parts.append(f"Documents: {', '.join(resolved_doc_names)}")
    if report.used_rag:
        meta_parts.append(f"Grounding: {report.grounding_status or 'grounded'}")
    ts = report.generated_at or report.created_at
    if ts is not None:
        meta_parts.append(f"Generated: {ts.strftime('%Y-%m-%d %H:%M UTC')}")

    pdf.ln(1)
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(95, 102, 112)
    pdf.multi_cell(pdf.epw, 5, _safe_pdf_text("  |  ".join(meta_parts)))
    pdf.ln(3)
    y = pdf.get_y()
    pdf.set_draw_color(210, 214, 220)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(5)

    blocks = parse_markdown_blocks(content)
    for block in blocks:
        pdf.set_x(pdf.l_margin)
        if block.kind == "heading":
            size = {1: 15, 2: 13, 3: 11.5}.get(block.level, 10.5)
            pdf.ln(2)
            pdf.set_x(pdf.l_margin)
            pdf.set_font("Helvetica", "B", size)
            pdf.set_text_color(20, 24, 30)
            pdf.multi_cell(
                pdf.epw,
                7,
                _safe_pdf_text(_strip_markdown_inline_for_plain(block.text)),
            )
            pdf.ln(1.5)
        elif block.kind == "paragraph":
            pdf.set_font("Helvetica", "", 10.5)
            pdf.set_text_color(38, 42, 48)
            pdf.multi_cell(
                pdf.epw,
                5.8,
                _safe_pdf_text(_strip_markdown_inline_for_plain(block.text)),
            )
            pdf.ln(2.5)
        elif block.kind == "bullet_list" and block.items:
            pdf.set_font("Helvetica", "", 10)
            pdf.set_text_color(38, 42, 48)
            for item in block.items:
                pdf.set_x(pdf.l_margin + 3)
                pdf.multi_cell(
                    max(20.0, pdf.epw - 3),
                    5.5,
                    _safe_pdf_text(f"*  {_strip_markdown_inline_for_plain(item)}"),
                )
            pdf.ln(2)
        elif block.kind == "ordered_list" and block.items:
            pdf.set_font("Helvetica", "", 10)
            pdf.set_text_color(38, 42, 48)
            for idx, item in enumerate(block.items, start=1):
                pdf.set_x(pdf.l_margin + 3)
                pdf.multi_cell(
                    max(20.0, pdf.epw - 3),
                    5.5,
                    _safe_pdf_text(f"{idx}.  {_strip_markdown_inline_for_plain(item)}"),
                )
            pdf.ln(2)
        elif block.kind == "blockquote":
            pdf.set_x(pdf.l_margin + 5)
            pdf.set_font("Helvetica", "I", 10)
            pdf.set_text_color(85, 92, 102)
            pdf.multi_cell(
                max(20.0, pdf.epw - 5),
                5.5,
                _safe_pdf_text(_strip_markdown_inline_for_plain(block.text)),
            )
            pdf.ln(2)
        elif block.kind == "code":
            pdf.set_font("Courier", "", 8.8)
            pdf.set_fill_color(244, 245, 247)
            pdf.set_text_color(30, 34, 40)
            for code_line in block.text.split("\n"):
                pdf.set_x(pdf.l_margin + 2)
                pdf.multi_cell(
                    max(20.0, pdf.epw - 4),
                    4.8,
                    _safe_pdf_text(code_line if code_line else " "),
                    fill=True,
                )
            pdf.ln(2.5)
        elif block.kind == "table" and block.headers:
            pdf.set_font("Helvetica", "", 9.2)
            pdf.set_text_color(30, 34, 40)
            headings_style = FontFace(emphasis="BOLD", color=20, fill_color=(236, 239, 244))
            with pdf.table(
                headings_style=headings_style,
                line_height=5.5,
                padding=2,
                width=pdf.epw,
            ) as table:
                hdr = table.row()
                for h_text in block.headers:
                    hdr.cell(_safe_pdf_text(_strip_markdown_inline_for_plain(h_text)))
                for row_vals in block.rows or []:
                    row = table.row()
                    for cell_val in row_vals:
                        row.cell(_safe_pdf_text(_strip_markdown_inline_for_plain(cell_val)))
            pdf.ln(3)
        elif block.kind == "hr":
            pdf.ln(2)
            cur_y = pdf.get_y()
            pdf.set_draw_color(210, 214, 220)
            pdf.line(pdf.l_margin, cur_y, pdf.w - pdf.r_margin, cur_y)
            pdf.ln(3)

    if report.citations:
        pdf.ln(3)
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(20, 24, 30)
        pdf.multi_cell(pdf.epw, 7, "Source References & Citations")
        pdf.ln(1)
        pdf.set_font("Helvetica", "", 9.2)
        pdf.set_text_color(60, 66, 74)
        for cit in report.citations:
            cid = cit.get("citation_id", "Ref")
            doc_name = cit.get("document_name", "Document")
            chunk_idx = cit.get("chunk_index", 0)
            pages = cit.get("page_numbers") or []
            page_info = f", pages {pages}" if pages else ""
            pdf.set_x(pdf.l_margin + 2)
            pdf.multi_cell(
                max(20.0, pdf.epw - 2),
                5,
                _safe_pdf_text(f"[{cid}] {doc_name} (chunk {chunk_idx}{page_info})"),
            )

    raw_out = pdf.output()
    return bytes(raw_out)
