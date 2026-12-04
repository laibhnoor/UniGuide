from pathlib import Path

import pymupdf
import pytest

from app.core.config import Settings
from app.ingestion import pdf_extractor
from app.ingestion.pdf_extractor import extract_pdf
from app.ingestion.schemas import AcademicLevel, DocumentInfo, ExtractionMethod, University

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "nust"


def _info(level=AcademicLevel.UG) -> DocumentInfo:
    return DocumentInfo(
        university=University.NUST,
        level=level,
        title="Test Handbook",
        version_label="Test",
        source_file="test.pdf",
    )


def _make_pdf(path: Path, with_image_only_page=False) -> Path:
    doc = pymupdf.open()
    for n in (1, 2):
        page = doc.new_page()
        page.insert_text((72, 40), str(n + 6))  # printed number in header, offset by 6
        page.insert_text((72, 120), "Policy text on this page. " * 5)
    page = doc.new_page()
    page.insert_text((72, 40), "ii")
    page.insert_text((72, 120), "Body " * 30)
    if with_image_only_page:
        page = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
        pix.clear_with(200)
        page.insert_image(pymupdf.Rect(50, 50, 200, 200), pixmap=pix)
    doc.save(path)
    return path


def test_text_and_printed_pages(tmp_path):
    pdf = _make_pdf(tmp_path / "a.pdf")
    out = extract_pdf(pdf, _info(), Settings())
    assert out.page_count == 3
    assert [p.pdf_page for p in out.pages] == [1, 2, 3]
    assert [p.printed_page for p in out.pages] == ["7", "8", "ii"]
    assert all(p.method == ExtractionMethod.TEXT for p in out.pages)
    assert "Policy text" in out.pages[0].text


def test_body_numbers_not_mistaken_for_page_numbers(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 300), "5")  # mid-page number, not a page number
    page.insert_text((72, 320), "Some body text " * 5)
    doc.save(tmp_path / "b.pdf")
    out = extract_pdf(tmp_path / "b.pdf", _info(), Settings())
    assert out.pages[0].printed_page is None


def test_image_only_page_uses_ocr_when_available(tmp_path, monkeypatch):
    pdf = _make_pdf(tmp_path / "c.pdf", with_image_only_page=True)
    monkeypatch.setattr(pdf_extractor, "_ocr_page", lambda page, lang: "Recovered scanned text " * 5)
    out = extract_pdf(pdf, _info(), Settings(ocr_enabled=True))
    assert out.pages[3].method == ExtractionMethod.OCR
    assert "Recovered scanned text" in out.pages[3].text


def test_image_only_page_left_empty_with_warning_when_ocr_unavailable(tmp_path, monkeypatch):
    pdf = _make_pdf(tmp_path / "d.pdf", with_image_only_page=True)
    monkeypatch.setattr(pdf_extractor, "_ocr_page", lambda page, lang: None)
    out = extract_pdf(pdf, _info(), Settings(ocr_enabled=True))
    assert out.pages[3].method == ExtractionMethod.EMPTY
    assert out.pages[3].text == ""  # never fabricated
    assert any("OCR unavailable" in w for w in out.warnings)
    assert out.empty_pages == [4]


# ---- Integration tests against the real NUST handbooks (skipped if absent) ----

REAL = [
    (RAW / "ug" / "UG-Student-Handbook-2026-28.10.2026.pdf", AcademicLevel.UG, 122),
    (RAW / "pg" / "PG-Student-Handbook-2026-28.10.2026.pdf", AcademicLevel.PG, 104),
]


@pytest.mark.parametrize("path,level,pages", REAL)
def test_real_handbook(path, level, pages):
    if not path.exists():
        pytest.skip("handbook not present")
    out = extract_pdf(path, _info(level), Settings())
    assert out.page_count == pages
    assert len(out.pages) == pages
    # Body pages: printed number = pdf page - 3 (PG) / - 4 (UG) offsets are verified loosely:
    detected = [p for p in out.pages if p.printed_page and p.printed_page.isdigit()]
    assert len(detected) > pages * 0.9
    nums = [int(p.printed_page) for p in detected]
    assert nums == sorted(nums), "printed page numbers must be monotonic"
    total_chars = sum(len(p.text) for p in out.pages)
    assert total_chars > 150_000
