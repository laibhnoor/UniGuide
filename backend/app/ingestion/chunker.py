"""Structure-aware chunking of NUST-style handbooks.

Structure recognised (from font size + numbering):
  Chapter N: Title      16pt heading
  Annex X (+ title)     14pt heading, then 16pt title
  1. Paragraph title.   sequential numbered paragraphs (the unit of policy)
  a. / (a) / (i)        sub-items, kept inside their paragraph

A chunk is one numbered paragraph (or several short adjacent ones merged, or a
long one split at sub-item/sentence boundaries). Every chunk keeps chapter, annex,
paragraph label and the exact printed/PDF page span so it can be cited.
Pages before the first chapter (cover, preface, contents) are not policy and are
skipped.
"""
from __future__ import annotations

import bisect
import hashlib
import re
from dataclasses import dataclass, field

from app.core.config import Settings, get_settings
from app.ingestion.schemas import Chunk, ExtractedDocument, ExtractionMethod

_HEADER_RE = re.compile(r"^NUST\s+(Under|Post)graduate\s+Student\s+Handbook$", re.I)
_CHAPTER_RE = re.compile(r"^chapter\s+(\d+)\s*:\s*(.*)$", re.I)
_ANNEX_RE = re.compile(r"^annex\s+([A-Z])$", re.I)
_PARA_RE = re.compile(r"^(\d{1,3})\.(?:\s+(.*))?$")
_MARKER_RE = re.compile(r"^(?:[a-z]\.|\([a-z0-9]{1,4}\))$")
_SENT_SPLIT = re.compile(r"(?<=[.;:])\s+(?=[A-Z(])")
_CHAPTER_SIZE = 15.5  # >= : chapter/annex title
_HEADING_SIZE = 13.5  # >= : annex header / sub-heading


@dataclass
class _Item:
    text: str
    size: float
    bold: bool
    lead: str
    pdf: int
    printed: str | None


@dataclass
class _Unit:
    chapter_number: int | None
    chapter_title: str | None
    annex: str | None
    para_first: int | None
    para_last: int | None
    headings: list[str] = field(default_factory=list)
    parts: list[tuple[str, int, str | None, bool]] = field(default_factory=list)  # (text, pdf, printed, newline_before)

    def words(self) -> int:
        return sum(len(t.split()) for t, *_ in self.parts)

    def label(self) -> str:
        if self.para_first is None:
            return self.annex or "Unnumbered text"
        heads = [_shorten(h) for h in self.headings if h]
        if self.para_first == self.para_last:
            return f"Para {self.para_first}" + (f". {heads[0]}" if heads else "")
        return f"Paras {self.para_first}-{self.para_last}" + (f": {'; '.join(heads)}" if heads else "")

    def flatten(self) -> tuple[str, list[int], list[tuple[int, str | None]]]:
        """Return full text plus a char-offset -> page map."""
        buf, starts, pages = [], [], []
        pos = 0
        for n, (text, pdf, printed, newline) in enumerate(self.parts):
            if n:
                buf.append("\n" if newline else " ")
                pos += 1
            starts.append(pos)
            pages.append((pdf, printed))
            buf.append(text)
            pos += len(text)
        return "".join(buf), starts, pages


def _shorten(text: str, limit: int = 80) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def _flatten_items(doc: ExtractedDocument) -> list[_Item]:
    items: list[_Item] = []
    for page in doc.pages:
        if page.method != ExtractionMethod.TEXT:
            continue
        for idx, ln in enumerate(page.lines):
            t = ln.text.strip()
            if not t or _HEADER_RE.match(t):
                continue
            if idx < 3 and page.printed_page and t == page.printed_page:
                continue  # printed page number in the header
            items.append(_Item(t, ln.size, ln.bold, ln.lead_bold, page.pdf_page, page.printed_page))
    return items


def _para_heading(items: list[_Item], i: int) -> str:
    """Bold lead-in of the first content line after a paragraph number."""
    parts: list[str] = []
    for k in range(i, min(i + 3, len(items))):
        it = items[k]
        if _MARKER_RE.match(it.text) or not it.lead:
            break
        parts.append(it.lead)
        if not it.bold:  # lead ended mid-line -> title complete
            break
    return " ".join(parts).strip().rstrip(".:").strip()


def build_units(doc: ExtractedDocument) -> tuple[list[_Unit], list[str]]:
    items = _flatten_items(doc)
    warnings: list[str] = []
    units: list[_Unit] = []

    chapter_no: int | None = None
    chapter_title: str | None = None
    annex: str | None = None
    last_para = 0
    cur: _Unit | None = None
    started = False
    skipped_front = 0

    def new_unit(para: int | None) -> _Unit:
        u = _Unit(chapter_no, chapter_title, annex, para, para)
        units.append(u)
        return u

    i = 0
    while i < len(items):
        it = items[i]

        m = _CHAPTER_RE.match(it.text) if it.size >= _CHAPTER_SIZE else None
        if m:
            title = [m.group(2).strip()]
            j = i + 1
            while j < len(items) and items[j].size >= _CHAPTER_SIZE and items[j].pdf == it.pdf:
                title.append(items[j].text)
                j += 1
            chapter_no, chapter_title = int(m.group(1)), " ".join(t for t in title if t)
            annex, last_para, cur, started = None, 0, None, True
            i = j
            continue

        am = _ANNEX_RE.match(it.text) if it.size >= _HEADING_SIZE and started else None
        if am:
            title, j = [], i + 1
            while j < len(items) and items[j].pdf == it.pdf:
                nxt = items[j]
                if nxt.size >= _CHAPTER_SIZE:
                    title.append(nxt.text)
                elif nxt.size >= _HEADING_SIZE and nxt.text.lower().startswith("to "):
                    pass  # "to Para 22 to Chapter 2" cross-reference line
                else:
                    break
                j += 1
            annex = f"Annex {am.group(1).upper()}"
            chapter_title = " ".join(title) or None
            chapter_no, last_para, cur = None, 0, None
            i = j
            continue

        if not started:
            skipped_front += 1
            i += 1
            continue

        pm = _PARA_RE.match(it.text) if it.size < _HEADING_SIZE else None
        if pm and annex is None and int(pm.group(1)) == last_para + 1:
            last_para = int(pm.group(1))
            cur = new_unit(last_para)
            cur.headings.append(_para_heading(items, i + 1 if not pm.group(2) else i))
            if pm.group(2):
                cur.parts.append((pm.group(2), it.pdf, it.printed, False))
            i += 1
            continue

        if cur is None:
            cur = new_unit(None)
        # A sub-item marker ("a.", "(i)") starts a new line; everything else continues the
        # current line. Each source line stays its own part so page attribution is exact.
        is_marker = bool(_MARKER_RE.match(it.text))
        after_marker = bool(cur.parts) and bool(_MARKER_RE.match(cur.parts[-1][0]))
        cur.parts.append((it.text, it.pdf, it.printed, is_marker and not after_marker))
        i += 1

    if skipped_front:
        warnings.append(f"Skipped {skipped_front} front-matter lines before the first chapter.")
    return [u for u in units if u.words() > 0], warnings


def _merge_short(units: list[_Unit], min_words: int, max_words: int) -> list[_Unit]:
    """Merge undersized units into the following unit of the same chapter/annex."""
    out: list[_Unit] = []
    for u in units:
        prev = out[-1] if out else None
        mergeable = bool(
            prev
            and prev.words() < min_words
            and prev.words() + u.words() <= max_words
            and (prev.chapter_number, prev.annex, prev.chapter_title)
            == (u.chapter_number, u.annex, u.chapter_title)
            and (prev.para_first is None) == (u.para_first is None)
        )
        if mergeable or _heading_only(prev, u):
            u.parts[0] = (*u.parts[0][:3], True)
            prev.parts.extend(u.parts)
            if prev.para_first is None:
                prev.para_first = u.para_first
            prev.para_last = u.para_last
            prev.headings.extend(u.headings)
        else:
            out.append(u)
    return out


def _heading_only(prev: _Unit | None, u: _Unit) -> bool:
    """An unnumbered stub (e.g. just 'General') that belongs with the next unit."""
    return bool(
        prev
        and prev.para_first is None
        and prev.words() < 8
        and (prev.chapter_number, prev.annex, prev.chapter_title)
        == (u.chapter_number, u.annex, u.chapter_title)
    )


def _word_windows(text: str, s: int, e: int, max_words: int) -> list[tuple[int, int]]:
    words = list(re.finditer(r"\S+", text[s:e]))
    if len(words) <= max_words:
        return [(s, e)]
    out = []
    for k in range(0, len(words), max_words):
        grp = words[k : k + max_words]
        out.append((s + grp[0].start(), s + grp[-1].end()))
    return out


def _split_spans(text: str, max_words: int) -> list[tuple[int, int]]:
    """Greedy-pack lines (sub-items) into spans <= max_words; split long lines by sentence."""
    segs: list[tuple[int, int]] = []
    pos = 0
    for line in text.split("\n"):
        end = pos + len(line)
        if len(line.split()) > max_words:
            sp = pos
            for m in _SENT_SPLIT.finditer(line):
                segs.append((sp, pos + m.start()))
                sp = pos + m.end()
            segs.append((sp, end))
            # Still too long (tables, lists without sentence punctuation): cut at word windows.
            segs = [
                w
                for seg in segs
                for w in _word_windows(text, seg[0], seg[1], max_words)
            ]
        else:
            segs.append((pos, end))
        pos = end + 1

    spans: list[tuple[int, int]] = []
    cs, ce, cw = None, None, 0
    for s, e in segs:
        w = len(text[s:e].split())
        if cs is not None and cw + w > max_words:
            spans.append((cs, ce))
            cs, cw = None, 0
        if cs is None:
            cs = s
        ce, cw = e, cw + w
    if cs is not None:
        spans.append((cs, ce))
    # Avoid a tiny orphan tail: fold it into the previous span if the result stays reasonable.
    if len(spans) > 1:
        ls, le = spans[-1]
        ps, pe = spans[-2]
        if len(text[ls:le].split()) < 40 and len(text[ps:le].split()) <= int(max_words * 1.4):
            spans[-2:] = [(ps, le)]
    return spans


def chunk_document(doc: ExtractedDocument, settings: Settings | None = None) -> tuple[list[Chunk], list[str]]:
    settings = settings or get_settings()
    units, warnings = build_units(doc)
    units = _merge_short(units, settings.chunk_min_words, settings.chunk_max_words)

    info = doc.info
    slug = re.sub(r"[^a-z0-9]+", "-", info.version_label.lower()).strip("-")
    doc_id = f"{info.university.value}-{info.level.value}-{slug}"
    chunks: list[Chunk] = []

    for u in units:
        text, starts, pages = u.flatten()
        for s, e in _split_spans(text, settings.chunk_max_words):
            piece = text[s:e].strip()
            if not piece:
                continue
            a = bisect.bisect_right(starts, s) - 1
            b = bisect.bisect_right(starts, max(s, e - 1)) - 1
            (pdf_a, pr_a), (pdf_b, pr_b) = pages[max(a, 0)], pages[max(b, 0)]
            chunks.append(
                Chunk(
                    chunk_id=f"{doc_id}:{len(chunks):04d}",
                    university=info.university,
                    level=info.level,
                    doc_title=info.title,
                    version_label=info.version_label,
                    source_file=info.source_file,
                    chapter_number=u.chapter_number,
                    chapter_title=u.chapter_title,
                    annex=u.annex,
                    section_label=u.label(),
                    pdf_page_start=pdf_a,
                    pdf_page_end=pdf_b,
                    printed_page_start=pr_a,
                    printed_page_end=pr_b,
                    text=piece,
                    word_count=len(piece.split()),
                    content_hash=hashlib.sha256(piece.encode("utf-8")).hexdigest()[:16],
                )
            )
    return chunks, warnings
