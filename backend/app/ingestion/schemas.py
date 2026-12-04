"""Data models produced by the ingestion stage.

Every page keeps BOTH the physical PDF page index and the page number printed on
the page. Citations shown to students must use the printed number (that is what
they see in the handbook); the PDF index is kept for verification/debugging.
"""
from enum import Enum

from pydantic import BaseModel, Field


class University(str, Enum):
    NUST = "nust"
    UOG = "uog"


class AcademicLevel(str, Enum):
    UG = "ug"
    PG = "pg"


class ExtractionMethod(str, Enum):
    TEXT = "text"      # native PDF text layer
    OCR = "ocr"        # recovered via OCR fallback
    EMPTY = "empty"    # no text and OCR unavailable/failed/not needed


class DocumentInfo(BaseModel):
    """Identity of a handbook. Carried on every page/chunk downstream."""

    university: University
    level: AcademicLevel
    title: str
    version_label: str = Field(description="e.g. 'Fall 2026 entry'")
    source_file: str


class LineInfo(BaseModel):
    """One text line with the font data needed for structure detection."""

    text: str
    size: float
    bold: bool = False  # every span on the line is bold
    lead_bold: str = ""  # text of the leading bold run (e.g. a paragraph title)


class PageContent(BaseModel):
    pdf_page: int = Field(ge=1, description="1-based physical page index in the PDF")
    printed_page: str | None = Field(
        default=None, description="Page number printed on the page (arabic or roman); None if absent"
    )
    text: str
    lines: list[LineInfo] = Field(default_factory=list)
    method: ExtractionMethod
    has_images: bool = False


class ExtractedDocument(BaseModel):
    info: DocumentInfo
    page_count: int
    pages: list[PageContent]
    warnings: list[str] = Field(default_factory=list)

    @property
    def empty_pages(self) -> list[int]:
        return [p.pdf_page for p in self.pages if p.method == ExtractionMethod.EMPTY]


class Chunk(BaseModel):
    """A retrievable passage with everything needed to cite it."""

    chunk_id: str
    university: University
    level: AcademicLevel
    doc_title: str
    version_label: str
    source_file: str
    chapter_number: int | None = None
    chapter_title: str | None = None
    annex: str | None = None  # e.g. "Annex A" when the chunk is inside an annex
    section_label: str  # e.g. "Para 29. Record of Results"
    pdf_page_start: int
    pdf_page_end: int
    printed_page_start: str | None = None
    printed_page_end: str | None = None
    text: str
    word_count: int
    content_hash: str

    @property
    def context_text(self) -> str:
        return build_context_text(
            self.doc_title, self.chapter_number, self.chapter_title, self.annex, self.section_label, self.text
        )


def build_context_text(
    doc_title: str,
    chapter_number: int | None,
    chapter_title: str | None,
    annex: str | None,
    section_label: str,
    text: str,
) -> str:
    """Passage prefixed with its location. This is what gets embedded and BM25-indexed,
    so queries like "Chapter 3 probation" can match on structure as well as content."""
    if annex:
        where = annex + (f" ({chapter_title})" if chapter_title else "")
    elif chapter_title:
        where = f"Chapter {chapter_number}: {chapter_title}"
    else:
        where = ""
    head = " | ".join(p for p in (doc_title, where, section_label) if p)
    return f"{head}\n{text}"
