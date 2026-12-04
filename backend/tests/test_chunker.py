import re
from pathlib import Path

import pymupdf
import pytest

from app.core.config import Settings
from app.ingestion.chunker import chunk_document
from app.ingestion.pdf_extractor import extract_pdf
from app.ingestion.schemas import (
    AcademicLevel,
    DocumentInfo,
    ExtractedDocument,
    ExtractionMethod,
    LineInfo,
    PageContent,
    University,
)

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "nust"


def _info(level=AcademicLevel.UG) -> DocumentInfo:
    return DocumentInfo(
        university=University.NUST,
        level=level,
        title="NUST Test Handbook",
        version_label="Fall 2026 entry",
        source_file="t.pdf",
    )


def L(text, size=12.0, bold=False, lead=""):
    return LineInfo(text=text, size=size, bold=bold, lead_bold=lead)


def _doc(pages: list[tuple[str, list[LineInfo]]]) -> ExtractedDocument:
    return ExtractedDocument(
        info=_info(),
        page_count=len(pages),
        pages=[
            PageContent(
                pdf_page=i + 1,
                printed_page=pr,
                text="x",
                lines=lines,
                method=ExtractionMethod.TEXT,
            )
            for i, (pr, lines) in enumerate(pages)
        ],
    )


SMALL = Settings(chunk_max_words=60, chunk_min_words=10)


def test_chapter_paragraph_and_pages():
    words = " ".join(["policy"] * 30)
    doc = _doc(
        [
            ("i", [L("Contents"), L("Chapter 1: Intro ........ 1")]),  # front matter, skipped
            (
                "1",
                [
                    L("1"),
                    L("NUST Undergraduate Student Handbook"),
                    L("Chapter 1: The University", 16, True),
                    L("1."),
                    L("Attendance. Students shall attend " + words, lead="Attendance."),
                    L("2."),
                    L("Grading. Grades are awarded " + words, lead="Grading."),
                ],
            ),
            ("2", [L("2"), L("NUST Undergraduate Student Handbook"), L("3."), L("Appeals. Students may appeal " + words, lead="Appeals.")]),
        ]
    )
    chunks, _ = chunk_document(doc, SMALL)
    assert [c.section_label for c in chunks] == [
        "Para 1. Attendance",
        "Para 2. Grading",
        "Para 3. Appeals",
    ]
    assert all(c.chapter_number == 1 and c.chapter_title == "The University" for c in chunks)
    assert chunks[2].printed_page_start == "2" and chunks[2].pdf_page_start == 3
    assert "Contents" not in " ".join(c.text for c in chunks)  # front matter dropped
    assert "NUST Undergraduate Student Handbook" not in " ".join(c.text for c in chunks)  # header dropped
    assert all(c.version_label == "Fall 2026 entry" and c.university == University.NUST for c in chunks)


def test_page_span_for_paragraph_crossing_pages():
    a, b = " ".join(["alpha"] * 20), " ".join(["beta"] * 20)
    doc = _doc(
        [
            ("5", [L("Chapter 2: X", 16, True), L("1."), L("Rule. " + a, lead="Rule.")]),
            ("6", [L("6"), L(b)]),
        ]
    )
    (c,) = chunk_document(doc, Settings(chunk_max_words=200, chunk_min_words=5))[0]
    assert (c.printed_page_start, c.printed_page_end) == ("5", "6")
    assert (c.pdf_page_start, c.pdf_page_end) == (1, 2)


def test_subitems_kept_in_paragraph_and_long_paragraph_split():
    items = []
    for ch in "abcdef":
        items += [L(f"{ch}."), L(" ".join([f"item{ch}"] * 25))]
    doc = _doc([("1", [L("Chapter 3: Y", 16, True), L("1."), L("Long. intro", lead="Long.")] + items)])
    chunks, _ = chunk_document(doc, SMALL)
    assert len(chunks) > 1
    assert all(c.section_label == "Para 1. Long" for c in chunks)
    assert all(c.word_count <= int(SMALL.chunk_max_words * 1.4) for c in chunks)
    joined = " ".join(c.text for c in chunks)
    for ch in "abcdef":
        assert f"item{ch}" in joined  # nothing lost


def test_short_paragraphs_merged_into_range_label():
    doc = _doc(
        [("1", [L("Chapter 1: Z", 16, True), L("1."), L("Aim. short one", lead="Aim."), L("2."), L("Scope. short two", lead="Scope.")])]
    )
    (c,) = chunk_document(doc, Settings(chunk_max_words=200, chunk_min_words=20))[0]
    assert c.section_label.startswith("Paras 1-2")


def test_out_of_sequence_number_is_not_a_new_paragraph():
    doc = _doc(
        [("1", [L("Chapter 1: Z", 16, True), L("1."), L("Rule. " + "w " * 30, lead="Rule."), L("7."), L("stray list number text")])]
    )
    chunks, _ = chunk_document(doc, Settings(chunk_max_words=200, chunk_min_words=5))
    assert len(chunks) == 1 and "stray list number" in chunks[0].text


def test_annex_detected_with_title():
    doc = _doc(
        [
            ("1", [L("Chapter 1: Z", 16, True), L("1."), L("Rule. " + "w " * 30, lead="Rule.")]),
            ("9", [L("Annex A", 14, True), L("to Para 22 to Chapter 2", 13.9), L("Re-Checking of Papers", 16, True), L("Form text " * 10)]),
        ]
    )
    chunks, _ = chunk_document(doc, Settings(chunk_max_words=200, chunk_min_words=5))
    annex = chunks[-1]
    assert annex.annex == "Annex A" and annex.chapter_number is None
    assert annex.chapter_title == "Re-Checking of Papers"
    assert annex.section_label == "Annex A"


# ---- Real handbooks: structural + citation-accuracy checks ----

REAL = [
    (RAW / "ug" / "UG-Student-Handbook-2026-28.10.2026.pdf", AcademicLevel.UG, "NUST Undergraduate Student Handbook", 14),
    (RAW / "pg" / "PG-Student-Handbook-2026-28.10.2026.pdf", AcademicLevel.PG, "NUST Postgraduate Student Handbook", 13),
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


@pytest.fixture(scope="module", params=REAL, ids=["ug", "pg"])
def real(request):
    path, level, title, n_chapters = request.param
    if not path.exists():
        pytest.skip("handbook not present")
    info = DocumentInfo(
        university=University.NUST, level=level, title=title, version_label="Fall 2026 entry", source_file=path.name
    )
    doc = extract_pdf(path, info, Settings())
    chunks, _ = chunk_document(doc, Settings())
    return path, chunks, n_chapters


def test_real_all_chapters_found(real):
    _, chunks, n_chapters = real
    assert {c.chapter_number for c in chunks if c.chapter_number} == set(range(1, n_chapters + 1))
    assert {c.annex for c in chunks if c.annex} == {f"Annex {x}" for x in "ABCDEF"}


def test_real_chunk_sizes_bounded(real):
    _, chunks, _ = real
    assert max(c.word_count for c in chunks) <= 300 * 1.4
    assert sum(c.word_count < 8 for c in chunks) <= 3


def _tokens(s: str) -> list[str]:
    """Letters-only lowercase tokens: ignores numbering, punctuation and line breaks."""
    s = re.sub(r"nust\s+(under|post)graduate\s+student\s+handbook", " ", s, flags=re.I)  # running header
    return re.findall(r"[a-z]+", s.lower())


def _found_with(window: list[str], needle: list[str], ok_pos) -> bool:
    n = len(needle)
    for i in range(len(window) - n + 1):
        if window[i : i + n] == needle and ok_pos(i, i + n - 1):
            return True
    return False


def test_real_citations_point_at_pages_containing_the_text(real):
    """The first words of every chunk must sit on its cited start page and the last
    words on its cited end page (matching across the page break, ignoring numbering)."""
    path, chunks, _ = real
    with pymupdf.open(path) as pdf:
        toks = {i + 1: _tokens(p.get_text()) for i, p in enumerate(pdf)}
    last = max(toks)
    bad = []
    for c in chunks:
        ct = _tokens(c.text)
        head, tail = ct[:5], ct[-5:]
        s, e = c.pdf_page_start, c.pdf_page_end
        w1 = toks[s] + toks.get(min(s + 1, last), [])
        ok_head = _found_with(w1, head, lambda i, j: i < len(toks[s]))
        w2 = toks.get(max(e - 1, 1), []) + toks[e]
        off = len(toks.get(max(e - 1, 1), [])) if e > 1 else 0
        ok_tail = _found_with(w2, tail, lambda i, j: j >= off)
        if not (ok_head and ok_tail):
            bad.append((c.chunk_id, c.section_label, s, e, ok_head, ok_tail))
    assert not bad, f"{len(bad)} chunks cite wrong pages: {bad[:5]}"


def test_real_printed_pages_consistent_with_offset(real):
    path, chunks, _ = real
    offset = 4 if "UG" in path.name else 3
    for c in chunks:
        assert c.printed_page_start == str(c.pdf_page_start - offset)
        assert c.printed_page_end == str(c.pdf_page_end - offset)


def test_real_chunk_ids_unique_and_ordered(real):
    _, chunks, _ = real
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids)) and ids == sorted(ids)
