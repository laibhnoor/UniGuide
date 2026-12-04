"""Guards the evaluation sets themselves: every gold phrase must exist verbatim (whitespace and
case-insensitive) in at least one chunk of the stated level, so a typo can never silently
lower a metric, and no question may simply copy its gold phrase."""
import json
import re
from pathlib import Path

import pytest

from app.core.config import Settings
from app.ingestion.chunker import chunk_document
from app.ingestion.pdf_extractor import extract_pdf
from app.ingestion.schemas import AcademicLevel, DocumentInfo, University

BACKEND = Path(__file__).resolve().parents[1]
RAW = BACKEND / "data" / "raw" / "nust"
SETS = ["retrieval_eval.json", "retrieval_eval_robustness.json"]


def _norm(s):
    return re.sub(r"\s+", " ", s).lower()


@pytest.fixture(scope="module")
def chunk_text():
    out = {}
    for level, f in (("ug", "ug/UG-Student-Handbook-2026-28.10.2026.pdf"), ("pg", "pg/PG-Student-Handbook-2026-28.10.2026.pdf")):
        path = RAW / f
        if not path.exists():
            pytest.skip("handbooks not present")
        info = DocumentInfo(university=University.NUST, level=AcademicLevel(level), title="t", version_label="v", source_file=path.name)
        chunks, _ = chunk_document(extract_pdf(path, info, Settings()), Settings())
        out[level] = [_norm(c.text) for c in chunks]
    return out


@pytest.mark.parametrize("name", SETS)
def test_every_gold_phrase_exists_in_the_handbook(name, chunk_text):
    items = json.loads((BACKEND / "data" / "eval" / name).read_text(encoding="utf-8"))["items"]
    assert items
    missing = [i["gold"] for i in items if not any(_norm(i["gold"]) in t for t in chunk_text[i["level"]])]
    assert not missing, missing


@pytest.mark.parametrize("name", SETS)
def test_questions_do_not_contain_their_gold_phrase(name):
    for i in json.loads((BACKEND / "data" / "eval" / name).read_text(encoding="utf-8"))["items"]:
        assert _norm(i["gold"]) not in _norm(i["question"])


def test_abstention_set_questions_really_are_out_of_scope(chunk_text):
    """Each absent term must be missing from BOTH handbooks, so abstaining is the only correct behaviour."""
    items = json.loads((BACKEND / "data" / "eval" / "abstention_eval.json").read_text(encoding="utf-8"))["items"]
    assert len(items) >= 8
    corpus = " ".join(" ".join(v) for v in chunk_text.values())
    for it in items:
        for term in it.get("absent_terms", []):
            assert term.lower() not in corpus, f"'{term}' appears in the handbooks; '{it['question']}' is answerable"
        assert it.get("absent_terms") or it.get("expect_reason"), it["question"]
