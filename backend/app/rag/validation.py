"""Deterministic checks applied to every LLM answer BEFORE a student sees it.

The model is untrusted. An answer is only shown if:
  1. every [n] marker refers to a passage that was actually supplied,
  2. every cited passage is backed by a quote that appears VERBATIM in that passage,
  3. every substantive sentence carries a citation (uncited sentences are removed).
Citations shown to users are built from database metadata elsewhere, never from model text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CITE_RE = re.compile(r"\[(\d+)\]")
_MIN_QUOTE_CHARS = 12
_MIN_WORDS_FOR_CLAIM = 5

_CHAR_MAP = str.maketrans(
    {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "}
)


def normalize(s: str) -> str:
    """Case-, whitespace- and typographic-quote-insensitive form for verbatim matching."""
    return re.sub(r"\s+", " ", s.translate(_CHAR_MAP)).strip().lower()


def quote_in_passage(quote: str, passage: str) -> bool:
    q = normalize(quote).strip(" .…\"'")
    return len(q) >= _MIN_QUOTE_CHARS and q in normalize(passage)


_TRAILING_MARKERS = re.compile(r"([.!?;:])[ \t]*((?:\[\d+\][ \t]*)+)")
_MARKER_CLUSTER = re.compile(r"(?:[ \t]*\[\d+\])+")


def canonicalize(answer: str) -> str:
    """Normalise citation markers: clusters like "[1] [2]" become " [1][2]" and sit before the
    sentence punctuation ("rule. [1]" -> "rule [1].")."""

    def move_before_punct(m: re.Match) -> str:
        return " " + "".join(f"[{n}]" for n in CITE_RE.findall(m.group(2))) + m.group(1) + " "

    def tidy_cluster(m: re.Match) -> str:
        return " " + "".join(f"[{n}]" for n in CITE_RE.findall(m.group(0)))

    answer = _TRAILING_MARKERS.sub(move_before_punct, answer.strip())
    answer = _MARKER_CLUSTER.sub(tidy_cluster, answer)
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in answer.split("\n")]
    return "\n".join(lines).strip()


def split_units(answer: str) -> list[str]:
    """Lines, further split into sentences. Operates on canonicalized text."""
    units: list[str] = []
    for line in answer.split("\n"):
        line = line.strip()
        if not line:
            continue
        units.extend(
            p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[\(\-•*])", line) if p.strip()
        )
    return units


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _has_number(num: str, text: str) -> bool:
    return re.search(r"(?<![\d.])" + re.escape(num) + r"(?!\d|\.\d)", text) is not None


def ungrounded_numbers(unit: str, passages: dict[int, str]) -> list[str]:
    """Numbers in a sentence that do not literally occur in the passages it cites."""
    marks = [int(m) for m in CITE_RE.findall(unit) if int(m) in passages]
    if not marks:
        return []
    cited_text = " ".join(passages[m] for m in marks)
    return [n for n in _NUM_RE.findall(CITE_RE.sub("", unit)) if not _has_number(n, cited_text)]


def _is_claim(unit: str) -> bool:
    text = CITE_RE.sub("", unit).strip(" -*•:")
    if unit.rstrip().endswith(":") and len(text.split()) <= 12:
        return False  # heading such as "NUST (UG):"
    return len(text.split()) >= _MIN_WORDS_FOR_CLAIM


is_claim = _is_claim


def remove_units(answer: str, units: set[str]) -> str:
    """Remove the given sentences from an answer; drop headings left with nothing under them."""
    keep = [u for u in split_units(answer) if u not in units]
    while keep and not CITE_RE.search(keep[-1]):
        keep.pop()
    return "\n".join(keep)


@dataclass
class ValidationResult:
    answer: str  # canonicalized answer
    cited: list[int] = field(default_factory=list)  # passage numbers in order of first citation
    invalid_markers: list[int] = field(default_factory=list)
    unsupported: list[int] = field(default_factory=list)  # cited, but no verbatim evidence
    uncited_sentences: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)  # sentences whose numbers are not in the cited text
    bad_quotes: list[tuple[int, str]] = field(default_factory=list)  # (passage, quote) not found verbatim
    verified_quotes: dict[int, list[str]] = field(default_factory=dict)
    passages: dict[int, str] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        return bool(self.cited) and not (
            self.invalid_markers or self.unsupported or self.uncited_sentences or self.ungrounded or self.bad_quotes
        )

    def problems(self) -> list[str]:
        out = []
        if not self.cited:
            out.append("The answer contains no [n] citations.")
        if self.invalid_markers:
            out.append(f"Citations refer to passages that do not exist: {sorted(set(self.invalid_markers))}.")
        if self.unsupported:
            out.append(
                f"Passages {sorted(set(self.unsupported))} are cited but no quote copied exactly from them was given."
            )
        if self.bad_quotes:
            out.append(
                "These quotes do not appear word-for-word in the passage they name (do not quote text that is not "
                "there): " + " | ".join(f"[{n}] {q}" for n, q in self.bad_quotes)
            )
        if self.uncited_sentences:
            out.append("These sentences have no citation: " + " | ".join(s[:120] for s in self.uncited_sentences))
        if self.ungrounded:
            out.append(
                "These sentences contain numbers that do not appear in the passages they cite: "
                + " | ".join(s[:120] for s in self.ungrounded)
            )
        return out


def validate(
    answer: str,
    evidence: list[dict],
    passages: dict[int, str],
    number_context: dict[int, str] | None = None,
) -> ValidationResult:
    """passages: {number: passage text}; evidence: [{"n": int, "quote": str}] from the model.
    number_context: text a number may be matched against (passage body PLUS its location label such as
    "Chapter 2 ... Para 26"); defaults to the passage text. Quotes are always checked against the body only."""
    answer = canonicalize(answer)
    markers = [int(m) for m in CITE_RE.findall(answer)]
    res = ValidationResult(answer=answer)
    res.invalid_markers = [m for m in markers if m not in passages]
    res.cited = list(dict.fromkeys(m for m in markers if m in passages))

    for ev in evidence or []:
        try:
            n, quote = int(ev["n"]), str(ev["quote"])
        except (KeyError, TypeError, ValueError):
            continue
        if n not in passages:
            continue
        if quote_in_passage(quote, passages[n]):
            res.verified_quotes.setdefault(n, []).append(quote.strip())
        else:  # "evidence" that is not in the passage it names signals a fabricated or misattributed claim
            res.bad_quotes.append((n, quote.strip()[:100]))
    res.unsupported = [n for n in res.cited if n not in res.verified_quotes]

    units = split_units(answer)
    res.uncited_sentences = [u for u in units if _is_claim(u) and not CITE_RE.search(u)]
    res.ungrounded = [u for u in units if ungrounded_numbers(u, number_context or passages)]
    res.passages = passages
    return res


def drop_unverified(res: ValidationResult) -> str:
    """Last resort: keep only sentences whose every marker is valid and backed by verified evidence."""
    keep = []
    for u in split_units(res.answer):
        marks = [int(m) for m in CITE_RE.findall(u)]
        if marks and all(m in res.verified_quotes for m in marks) and u not in res.ungrounded:
            keep.append(u)
        elif not marks and not _is_claim(u):
            keep.append(u)  # headings
    while keep and not CITE_RE.search(keep[-1]):  # drop headings left with nothing under them
        keep.pop()
    return "\n".join(keep)


def renumber(answer: str, order: list[int]) -> str:
    """Rewrite markers so cited passages are numbered 1..k in order of first appearance."""
    mapping = {old: new for new, old in enumerate(order, 1)}
    return CITE_RE.sub(lambda m: f"[{mapping[int(m.group(1))]}]" if int(m.group(1)) in mapping else "", answer)
