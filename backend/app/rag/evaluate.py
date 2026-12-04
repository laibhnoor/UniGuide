"""End-to-end answer evaluation against the real pipeline.

Answerable sets (same gold phrases as the retrieval eval):
  answered   - the assistant produced an answer instead of abstaining
  grounded   - a CITED passage contains the gold phrase (the citation points at the real policy text)
  level_ok   - every citation is from the requested level (UG/PG never mixed up)
Abstention set (questions the handbooks do not cover):
  abstained  - the assistant declined instead of guessing
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.rag.service import RagService
from app.rag.validation import CITE_RE


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).lower()


@dataclass
class Row:
    question: str
    answered: bool = False
    grounded: bool = False
    level_ok: bool = True
    reason: str | None = None
    seconds: float = 0.0
    note: str = ""


@dataclass
class Report:
    answerable: list[Row] = field(default_factory=list)
    abstention: list[Row] = field(default_factory=list)

    def summary(self) -> str:
        a, b = self.answerable, self.abstention
        pct = lambda n, d: f"{n}/{d} ({(100 * n / d if d else 0):.0f}%)"
        lines = [
            "ANSWERABLE QUESTIONS",
            f"  answered           {pct(sum(r.answered for r in a), len(a))}",
            f"  cited gold passage {pct(sum(r.grounded for r in a), len(a))}",
            f"  level labels right {pct(sum(r.level_ok for r in a if r.answered), sum(r.answered for r in a))}",
            "OUT-OF-SCOPE QUESTIONS",
            f"  correctly abstained {pct(sum(not r.answered for r in b), len(b))}",
            f"mean latency {sum(r.seconds for r in a + b) / max(1, len(a + b)):.1f}s",
        ]
        bad = [r for r in a if not (r.answered and r.grounded)] + [r for r in b if r.answered]
        if bad:
            lines.append("PROBLEMS")
            for r in bad:
                kind = "answered but should abstain" if r in b else f"not grounded (reason={r.reason}) {r.note}"
                lines.append(f"  - {r.question} -> {kind}")
        return "\n".join(lines)


def run_answerable(service: RagService, db: Session, path: Path) -> list[Row]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = []
    for it in data["items"]:
        t = time.time()
        out = service.run(db, it["question"], [data["university"]], it["level"])
        row = Row(it["question"], answered=not out.abstained, reason=out.reason, seconds=time.time() - t)
        if row.answered:
            row.grounded = any(_norm(it["gold"]) in _norm(c.text) for c in out.used)
            row.level_ok = all(c.level == it["level"] for c in out.used)
            row.note = "" if row.grounded else f"answer: {out.answer[:140]!r}"
            # Every marker in the shown answer must map to a returned citation.
            nums = {int(m) for m in CITE_RE.findall(out.answer)}
            assert nums <= {c.number for c in out.citations}, "answer cites a number with no citation"
        rows.append(row)
    return rows


def run_abstention(service: RagService, db: Session, path: Path) -> list[Row]:
    rows = []
    for it in json.loads(Path(path).read_text(encoding="utf-8"))["items"]:
        t = time.time()
        out = service.run(db, it["question"], it.get("universities"), it.get("level"))
        row = Row(it["question"], answered=not out.abstained, reason=out.reason, seconds=time.time() - t)
        if row.answered:
            row.note = f"answer: {out.answer[:140]!r}"
        rows.append(row)
    return rows
