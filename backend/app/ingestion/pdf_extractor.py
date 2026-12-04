"""PDF text extraction with page information and OCR fallback.

Design notes
- Native text layer first (PyMuPDF). OCR is attempted only for pages whose text
  layer is (nearly) empty AND that contain images, i.e. likely scanned pages.
- If OCR is unavailable (no Tesseract) the page is marked EMPTY and a warning is
  recorded. We never fabricate text.
- The printed page number is detected from header/footer margins so that
  citations can match what students see in the handbook.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import pymupdf

from app.core.config import Settings, get_settings
from app.ingestion.schemas import (
    DocumentInfo,
    ExtractedDocument,
    ExtractionMethod,
    LineInfo,
    PageContent,
)

logger = logging.getLogger(__name__)

_PAGE_NO_RE = re.compile(r"^(\d{1,4}|[ivxlcIVXLC]{1,7})$")
_MARGIN_FRACTION = 0.10  # top/bottom 10% of the page counts as header/footer


def detect_printed_page(page: pymupdf.Page) -> str | None:
    """Return the page number printed in the header/footer margin, if any."""
    height = page.rect.height
    top, bottom = height * _MARGIN_FRACTION, height * (1 - _MARGIN_FRACTION)
    candidates: list[tuple[float, str]] = []
    for x0, y0, x1, y1, text, *_ in page.get_text("blocks"):
        if y1 > top and y0 < bottom:
            continue  # block is in the body area
        for line in text.splitlines():
            line = line.strip()
            if _PAGE_NO_RE.match(line):
                candidates.append((y0, line))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]  # topmost match (headers precede footers)


def extract_lines(page: pymupdf.Page) -> list[LineInfo]:
    """Text lines with font size/bold, in reading order of the PDF content stream."""
    out: list[LineInfo] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in line["spans"]).strip()
            bold = all((s["flags"] & 16) or "bold" in s["font"].lower() for s in spans)
            lead = ""
            for s in line["spans"]:
                if not s["text"].strip() or (s["flags"] & 16) or "bold" in s["font"].lower():
                    lead += s["text"]
                else:
                    break
            out.append(
                LineInfo(
                    text=text,
                    size=round(max(s["size"] for s in spans), 1),
                    bold=bool(bold),
                    lead_bold=lead.strip(),
                )
            )
    return out


def _configure_tesseract(settings: Settings) -> None:
    if settings.tesseract_path:
        os.environ["TESSDATA_PREFIX"] = os.environ.get("TESSDATA_PREFIX", "")
        tess_dir = str(Path(settings.tesseract_path).parent)
        if tess_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = tess_dir + os.pathsep + os.environ.get("PATH", "")


def _ocr_page(page: pymupdf.Page, language: str) -> str | None:
    """OCR one page. Returns None when OCR is unavailable or fails."""
    try:
        tp = page.get_textpage_ocr(language=language, dpi=300, full=True)
        return page.get_text(textpage=tp).strip()
    except Exception as exc:  # Tesseract missing, language data missing, etc.
        logger.warning("OCR unavailable/failed on page %d: %s", page.number + 1, exc)
        return None


def extract_pdf(
    pdf_path: Path | str,
    info: DocumentInfo,
    settings: Settings | None = None,
) -> ExtractedDocument:
    settings = settings or get_settings()
    _configure_tesseract(settings)
    pdf_path = Path(pdf_path)

    pages: list[PageContent] = []
    warnings: list[str] = []
    ocr_unavailable_warned = False

    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            pdf_no = page.number + 1
            text = page.get_text("text").strip()
            has_images = bool(page.get_images())
            method = ExtractionMethod.TEXT

            if len(text) < settings.ocr_min_chars:
                if has_images and settings.ocr_enabled:
                    ocr_text = _ocr_page(page, settings.ocr_language)
                    if ocr_text and len(ocr_text) >= settings.ocr_min_chars:
                        text, method = ocr_text, ExtractionMethod.OCR
                    else:
                        method = ExtractionMethod.EMPTY
                        if ocr_text is None and not ocr_unavailable_warned:
                            warnings.append(
                                "OCR unavailable (is Tesseract installed?); image-only pages left empty."
                            )
                            ocr_unavailable_warned = True
                else:
                    method = ExtractionMethod.EMPTY if not text else ExtractionMethod.TEXT

            pages.append(
                PageContent(
                    pdf_page=pdf_no,
                    printed_page=detect_printed_page(page),
                    text=text,
                    lines=extract_lines(page) if method == ExtractionMethod.TEXT else [],
                    method=method,
                    has_images=has_images,
                )
            )
        page_count = doc.page_count

    empties = [p.pdf_page for p in pages if p.method == ExtractionMethod.EMPTY]
    if empties:
        warnings.append(f"{len(empties)} page(s) with no extractable text: {empties}")

    return ExtractedDocument(info=info, page_count=page_count, pages=pages, warnings=warnings)
