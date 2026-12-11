"""Helpers to build synthetic PDF, DOCX, and TXT files strictly for testing."""

import io
import zlib
from pathlib import Path

from docx import Document as DocxDocument
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)


def _pdf_page_with_text(text: str) -> DecodedStreamObject:
    safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 720 Td ({safe_text}) Tj ET".encode("latin-1", errors="replace")
    stream = DecodedStreamObject()
    stream.set_data(content)
    return stream


def build_synthetic_pdf(
    path: Path,
    pages_text: list[str],
    *,
    encrypt_password: str | None = None,
    title: str | None = None,
) -> Path:
    writer = PdfWriter()
    for text in pages_text:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            font_dict = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            font_ref = writer._add_object(font_dict)
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
            )
            stream_ref = writer._add_object(_pdf_page_with_text(text))
            page[NameObject("/Contents")] = stream_ref

    if title:
        writer.add_metadata({"/Title": title, "/Author": "RAIHA Test Suite"})
    if encrypt_password:
        writer.encrypt(encrypt_password)

    with open(path, "wb") as handle:
        writer.write(handle)
    return path


def build_image_only_pdf(path: Path) -> Path:
    """Construct a valid single-page PDF containing an embedded 1x1 RGB XObject image and no text."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    raw_pixel = zlib.compress(b"\x00\xff\x00")
    img_stream = DecodedStreamObject()
    img_stream.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/FlateDecode"),
        }
    )
    img_stream._data = raw_pixel
    img_ref = writer._add_object(img_stream)

    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): img_ref}),
            NameObject("/ProcSet"): ArrayObject(
                [NameObject("/PDF"), NameObject("/ImageC")]
            ),
        }
    )
    draw_cmd = DecodedStreamObject()
    draw_cmd.set_data(b"q 100 0 0 100 100 600 cm /Im0 Do Q")
    page[NameObject("/Contents")] = writer._add_object(draw_cmd)

    with open(path, "wb") as handle:
        writer.write(handle)
    return path


def build_synthetic_docx(
    path: Path,
    *,
    heading: str | None = None,
    paragraphs: list[str] | None = None,
    table_rows: list[list[str]] | None = None,
    title: str | None = None,
) -> Path:
    doc = DocxDocument()
    if title:
        doc.core_properties.title = title
        doc.core_properties.author = "RAIHA Test Suite"
    if heading:
        doc.add_heading(heading, level=1)
    for p in paragraphs or []:
        doc.add_paragraph(p)
    if table_rows:
        cols = max(len(r) for r in table_rows)
        tbl = doc.add_table(rows=len(table_rows), cols=cols)
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val

    buf = io.BytesIO()
    doc.save(buf)
    path.write_bytes(buf.getvalue())
    return path
