import codecs
from pathlib import Path

import pytest

from app.ingestion.extractors.base import (
    EmptyDocumentError,
    EncryptedDocumentError,
    ExtractionLimitExceededError,
    MalformedDocumentError,
    OCRRequiredError,
    UnsupportedEncodingError,
)
from app.ingestion.extractors.docx_extractor import DOCXExtractor
from app.ingestion.extractors.pdf_extractor import PDFExtractor
from app.ingestion.extractors.txt_extractor import TXTExtractor
from tests.synthetic_docs import (
    build_image_only_pdf,
    build_synthetic_docx,
    build_synthetic_pdf,
)


def test_pdf_single_multi_empty_page_and_metadata(tmp_path: Path):
    extractor = PDFExtractor()

    single = build_synthetic_pdf(
        tmp_path / "single.pdf",
        ["Hello RAIHA single page"],
        title="Single Spec",
    )
    res_single = extractor.extract(single)
    assert res_single.page_count == 1
    assert len(res_single.pages) == 1
    assert res_single.pages[0].page_number == 1
    assert "Hello RAIHA single page" in res_single.pages[0].text
    assert res_single.metadata["title"] == "Single Spec"

    multi = build_synthetic_pdf(
        tmp_path / "multi.pdf",
        ["Page One Content", "", "Page Three Content"],
    )
    res_multi = extractor.extract(multi)
    assert res_multi.page_count == 3
    assert [p.page_number for p in res_multi.pages] == [1, 2, 3]
    assert "Page One Content" in res_multi.pages[0].text
    assert res_multi.pages[1].text.strip() == ""
    assert "Page Three Content" in res_multi.pages[2].text


def test_pdf_malformed_encrypted_ocr_empty_and_limits(tmp_path: Path):
    extractor = PDFExtractor()

    malformed = tmp_path / "bad.pdf"
    malformed.write_bytes(b"%PDF-1.4\nnot valid pdf objects")
    with pytest.raises(MalformedDocumentError):
        extractor.extract(malformed)

    encrypted = build_synthetic_pdf(
        tmp_path / "secret.pdf",
        ["Confidential"],
        encrypt_password="secret",
    )
    with pytest.raises(EncryptedDocumentError):
        extractor.extract(encrypted)

    scanned = build_image_only_pdf(tmp_path / "scanned.pdf")
    with pytest.raises(OCRRequiredError):
        extractor.extract(scanned)

    blank_only = build_synthetic_pdf(tmp_path / "blank.pdf", [""])
    with pytest.raises(EmptyDocumentError):
        extractor.extract(blank_only)

    many_pages = build_synthetic_pdf(
        tmp_path / "large.pdf",
        ["P1", "P2", "P3", "P4"],
    )
    with pytest.raises(ExtractionLimitExceededError):
        extractor.extract(many_pages, max_pages=2)


def test_docx_extraction_headings_paragraphs_tables_empty_and_malformed(tmp_path: Path):
    extractor = DOCXExtractor()

    rich = build_synthetic_docx(
        tmp_path / "arch.docx",
        heading="System Overview",
        paragraphs=["First body paragraph.", "Second body paragraph."],
        table_rows=[
            ["Component", "Role"],
            ["PostgreSQL", "Durable metadata"],
        ],
        title="Architecture Doc",
    )
    res = extractor.extract(rich)
    text = res.combined_text
    assert "# System Overview" in text
    assert "First body paragraph." in text
    assert "PostgreSQL | Durable metadata" in text
    # Verify table contents are not duplicated twice in output
    assert text.count("Durable metadata") == 1
    assert res.metadata["title"] == "Architecture Doc"
    assert res.metadata["table_count"] == 1
    assert res.metadata["heading_count"] == 1

    empty_docx = build_synthetic_docx(tmp_path / "empty.docx")
    with pytest.raises(EmptyDocumentError):
        extractor.extract(empty_docx)

    bad_docx = tmp_path / "bad.docx"
    bad_docx.write_bytes(b"not a zip archive")
    with pytest.raises(MalformedDocumentError):
        extractor.extract(bad_docx)


def test_txt_extraction_utf8_bom_unicode_and_invalid_bytes(tmp_path: Path):
    extractor = TXTExtractor()

    utf8_file = tmp_path / "utf8.txt"
    utf8_file.write_text("RAIHA Unicode: café — αβγ", encoding="utf-8")
    res_utf8 = extractor.extract(utf8_file)
    assert "café — αβγ" in res_utf8.combined_text
    assert res_utf8.metadata["encoding"] == "utf-8"

    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(codecs.BOM_UTF8 + "BOM clean line".encode("utf-8"))
    res_bom = extractor.extract(bom_file)
    assert res_bom.combined_text == "BOM clean line"
    assert not res_bom.combined_text.startswith("\ufeff")
    assert res_bom.metadata["encoding"] == "utf-8-sig"

    invalid_bin = tmp_path / "binary.txt"
    invalid_bin.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00IHDR")
    with pytest.raises(UnsupportedEncodingError):
        extractor.extract(invalid_bin)
