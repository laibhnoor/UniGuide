import json

import pytest

from app.core.config import Settings
from app.db import repository as repo
from app.db.models import ChatMessage
from app.llm.deepseek import LLMError
from app.rag import prompts
from app.rag.schemas import ChatRequest
from app.rag.service import QuestionError, RagService
from app.retrieval.indexing import build_bm25_index
from app.retrieval.retriever import HybridRetriever
from tests.test_retrieval import LengthReranker, _register

PROB = "A student is placed on probation when the CGPA is less than 2.00 and the student does not qualify for withdrawal."
ATT = "A student shall not be allowed to appear in the final examination if attendance is less than 75 percent."
HOSTEL = "Hostel allotment is based on merit and distance from the campus."
PHD = "A PhD student will be withdrawn when the CGPA remains below 3.50 on completion of coursework."
UOG_PROB = "At the University of Gujrat a student is placed on probation when the CGPA is less than 2.20 in a semester."

Q_PROB = "when is a student placed on probation"


class ScriptedLLM:
    """verify=None approves every sentence; pass a list of responses to script the fact-checker."""

    def __init__(self, answers=(), condense=None, conflicts=None, verify=None):
        self.answers, self.condense, self.conflicts, self.calls = list(answers), condense, conflicts, []
        self.verify = None if verify is None else list(verify)

    def complete(self, system, user, **kw):
        self.calls.append((system, user, kw))
        if system == prompts.SYSTEM_ANSWER:
            r = self.answers.pop(0)
        elif system == prompts.SYSTEM_CONDENSE:
            r = self.condense
        elif system == prompts.SYSTEM_CONFLICT:
            r = self.conflicts
        elif system == prompts.SYSTEM_VERIFY:
            if self.verify is None:
                ids = __import__("re").findall(r"^S(\d+):", user, __import__("re").M)
                r = {"results": [{"id": int(i), "supported": True, "missing": ""} for i in ids]}
            else:
                r = self.verify.pop(0)
        else:
            raise AssertionError("unexpected prompt")
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    def of(self, system):
        return [c for c in self.calls if c[0] == system]


def good(answer, *ev, not_covered=""):
    return {"answerable": True, "answer": answer, "evidence": [{"n": n, "quote": q} for n, q in ev], "not_covered": not_covered}


NOT_ANSWERABLE = {"answerable": False, "answer": "", "evidence": [], "not_covered": "the exact fee"}


def make(db, tmp_path, llm, reranker=None, **settings):
    docs = [
        _register(db, tmp_path, "nust", "ug", "Fall 2026 entry", [PROB, ATT, HOSTEL]),
        _register(db, tmp_path, "nust", "pg", "Fall 2026 entry", [PHD]),
    ]
    s = Settings(min_relevance=0.3, final_top_k=4, max_question_chars=200, **settings)
    retr = HybridRetriever(None, None, build_bm25_index(db), reranker or LengthReranker(), s)
    return RagService(retr, llm, s), docs, s


def ask(svc, db, q, **kw):
    return svc.answer(db, ChatRequest(question=q, **kw))


# ------------------------------------------------------------------ happy path & citations


def test_grounded_answer_with_citations_built_from_database(db, tmp_path):
    llm = ScriptedLLM([good("A student is placed on probation when the CGPA is below 2.00 [1].", (1, "CGPA is less than 2.00 and the student does not qualify"))])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert not r.abstained and "[1]" in r.answer
    c = r.citations[0]
    assert (c.number, c.university, c.level, c.version) == (1, "nust", "ug", "Fall 2026 entry")
    assert c.chapter == "Chapter 3: Academic Deficiencies" and c.section == "Para 1" and c.pages == "6" and c.pdf_pages == "10"
    assert c.document == "NUST UG Handbook" and c.excerpt == PROB
    assert c.quotes == ["CGPA is less than 2.00 and the student does not qualify"]
    assert any(n.kind == "sources" and "Fall 2026 entry" in n.message for n in r.notices)
    # thinking mode is off and JSON mode is on for generation
    kw = llm.of(prompts.SYSTEM_ANSWER)[0][2]
    assert kw["json_mode"] is True and kw["thinking"] is False


def test_citations_are_renumbered_in_order_of_first_use(db, tmp_path):
    # Passages are numbered in handbook order: [1] = probation (chunk 0), [2] = attendance (chunk 1).
    # The model cites attendance first, so the shown numbering must follow first use.
    llm = ScriptedLLM([good("Attendance under 75 percent bars exams [2]. Probation applies below a 2.00 CGPA [1].",
                           (2, "attendance is less than 75 percent"), (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "probation CGPA attendance final examination", universities=["nust"], level="ug")
    nums = [int(x) for x in __import__("re").findall(r"\[(\d+)\]", r.answer)]
    assert nums == [1, 2] and [c.number for c in r.citations] == [1, 2]
    assert "attendance" in r.citations[0].excerpt.lower() and "probation" in r.citations[1].excerpt.lower()


def test_passages_are_presented_in_handbook_reading_order(db, tmp_path):
    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    ask(svc, db, "probation CGPA attendance final examination", universities=["nust"], level="ug")
    prompt = llm.of(prompts.SYSTEM_ANSWER)[0][1]
    assert prompt.index("probation when the CGPA") < prompt.index("final examination if attendance")  # chunk 0 before chunk 1


# ------------------------------------------------------------------ verification & repair


def test_invalid_citation_triggers_one_repair_then_succeeds(db, tmp_path):
    llm = ScriptedLLM([
        good("Probation applies when the CGPA is below 2.00 [9].", (9, "CGPA is less than 2.00")),
        good("Probation applies when the CGPA is below 2.00 [1].", (1, "CGPA is less than 2.00")),
    ])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert not r.abstained and len(llm.of(prompts.SYSTEM_ANSWER)) == 2
    repair_prompt = llm.of(prompts.SYSTEM_ANSWER)[1][1]
    assert "rejected by an automatic checker" in repair_prompt and "do not exist" in repair_prompt


def test_fabricated_quote_never_reaches_the_student(db, tmp_path):
    bad = good("Probation applies when the CGPA is below 2.50 [1].", (1, "CGPA is less than 2.50 and no appeal"))
    llm = ScriptedLLM([bad, bad])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "unverifiable" and r.citations == []
    assert "2.50" not in r.answer


def test_partially_verified_answer_keeps_only_supported_sentences(db, tmp_path):
    ans = "Probation applies when the CGPA is below 2.00 [1].\nStudents then lose all hostel privileges permanently."
    ok = good(ans, (1, "CGPA is less than 2.00"))
    svc, *_ = make(db, tmp_path, ScriptedLLM([ok, ok]))
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert not r.abstained and "hostel privileges" not in r.answer and "[1]" in r.answer
    assert any(n.kind == "removed_unverified" for n in r.notices)


def test_model_saying_not_answerable_abstains_with_reason(db, tmp_path):
    llm = ScriptedLLM([NOT_ANSWERABLE])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "probation fee amount", universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "not_in_handbook" and r.citations == []
    assert "the exact fee" in r.answer and "NUST UG (Fall 2026 entry)" in r.answer


def test_llm_failure_or_garbage_fails_closed(db, tmp_path):
    llm = ScriptedLLM([LLMError("down")])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "generation_failed" and r.citations == []


@pytest.mark.parametrize("garbage", ["not json at all", "[1, 2]"])
def test_unparseable_model_output_fails_closed(db, tmp_path, garbage):
    svc, *_ = make(db, tmp_path, ScriptedLLM([garbage]))
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "generation_failed"


# ------------------------------------------------------------------ gating & coverage


def test_irrelevant_passages_abstain_without_calling_the_answer_model(db, tmp_path):
    class Low:
        def score(self, q, p):
            return [0.1] * len(p)

    llm = ScriptedLLM([])
    svc, *_ = make(db, tmp_path, llm, reranker=Low())
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "low_relevance"
    assert llm.calls == []  # no tokens spent, nothing to hallucinate from


def test_question_with_no_keyword_match_abstains_no_sources(db, tmp_path):
    llm = ScriptedLLM([])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "weather forecast tomorrow", universities=["nust"])
    assert r.abstained and r.abstain_reason == "no_sources" and llm.calls == []


def test_university_without_a_handbook_is_reported_not_guessed(db, tmp_path):
    llm = ScriptedLLM([])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["uog"], level="ug")
    assert r.abstained and r.abstain_reason == "no_sources" and llm.calls == []
    assert any(n.kind == "missing_source" and "UOG" in n.message for n in r.notices)


def test_level_is_filtered_and_labelled(db, tmp_path):
    llm = ScriptedLLM([good("A PhD student is withdrawn when the CGPA stays below 3.50 [1].", (1, "CGPA remains below 3.50"))])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "when is a PhD student withdrawn CGPA", universities=["nust"], level="pg")
    assert not r.abstained and r.citations[0].level == "pg"
    user_prompt = llm.of(prompts.SYSTEM_ANSWER)[0][1]
    assert "Level: Postgraduate (PG)" in user_prompt and "Undergraduate" not in user_prompt


def test_no_level_searches_both_levels_and_labels_each(db, tmp_path):
    llm = ScriptedLLM([good("UG: probation below 2.00 CGPA [1].\nPG: PhD withdrawal below 3.50 CGPA [2].",
                           (1, "CGPA is less than 2.00"), (2, "CGPA remains below 3.50"))])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "CGPA below probation withdrawn", universities=["nust"])
    p = llm.of(prompts.SYSTEM_ANSWER)[0][1]
    assert "Level: Undergraduate (UG)" in p and "Level: Postgraduate (PG)" in p
    assert {c.level for c in r.citations} == {"ug", "pg"}


# ------------------------------------------------------------------ comparison


def _two_unis(db, tmp_path, llm, with_uog=True):
    svc, docs, s = make(db, tmp_path, llm)
    if with_uog:
        _register(db, tmp_path, "uog", "ug", "Fall 2026 entry", [UOG_PROB])
        svc.retriever.bm25 = build_bm25_index(db)
    return svc


def test_comparison_retrieves_each_university_and_presents_separately(db, tmp_path):
    llm = ScriptedLLM([good("NUST (UG):\n- Probation applies below a 2.00 CGPA [1].\nUOG (UG):\n- Probation applies below a 2.20 CGPA [2].",
                           (1, "CGPA is less than 2.00"), (2, "CGPA is less than 2.20"))])
    svc = _two_unis(db, tmp_path, llm)
    r = ask(svc, db, "compare probation CGPA", universities=["nust", "uog"], level="ug")
    prompt = llm.of(prompts.SYSTEM_ANSWER)[0][1]
    assert "University: NUST" in prompt and "University: UOG" in prompt
    assert "present each university separately" in prompt
    assert {c.university for c in r.citations} == {"nust", "uog"} and not r.abstained


def test_comparison_with_one_missing_university_says_so(db, tmp_path):
    llm = ScriptedLLM([good("NUST (UG):\n- Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc = _two_unis(db, tmp_path, llm, with_uog=False)
    r = ask(svc, db, "compare probation CGPA", universities=["nust", "uog"], level="ug")
    assert not r.abstained and {c.university for c in r.citations} == {"nust"}
    assert any(n.kind == "missing_source" and "UOG" in n.message for n in r.notices)
    assert "do not state anything about UOG" in llm.of(prompts.SYSTEM_ANSWER)[0][1]


def test_universities_are_detected_from_the_question_when_not_selected(db, tmp_path):
    llm = ScriptedLLM([good("UOG probation text [1].", (1, "x"))])
    svc = _two_unis(db, tmp_path, llm, with_uog=False)
    r = ask(svc, db, "What is the UOG probation policy?")  # no filter; UOG has no handbook
    assert r.abstained and any(n.kind == "missing_source" for n in r.notices)


# ------------------------------------------------------------------ follow-ups & persistence


def test_follow_up_is_rewritten_using_history_and_messages_are_stored(db, tmp_path):
    llm = ScriptedLLM(
        [good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00")),
         good("Attendance below 75 percent bars exams [1].", (1, "attendance is less than 75 percent"))],
        condense={"question": "What attendance is required to sit the final examination?"},
    )
    svc, *_ = make(db, tmp_path, llm)
    r1 = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r1.standalone_question is None and llm.of(prompts.SYSTEM_CONDENSE) == []  # no history yet
    r2 = ask(svc, db, "and what about attendance?", session_id=r1.session_id, universities=["nust"], level="ug")
    assert r2.session_id == r1.session_id
    assert r2.standalone_question == "What attendance is required to sit the final examination?"
    cond_prompt = llm.of(prompts.SYSTEM_CONDENSE)[0][1]
    assert "probation" in cond_prompt.lower() and "and what about attendance?" in cond_prompt
    assert "attendance" in r2.citations[0].excerpt.lower()
    msgs = db.query(ChatMessage).order_by(ChatMessage.id).all()
    assert [m.role for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[3].citations[0]["number"] == 1 and msgs[3].abstained is False


def test_condense_failure_falls_back_to_the_raw_question(db, tmp_path):
    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))] * 2, condense=LLMError("x"))
    svc, *_ = make(db, tmp_path, llm)
    r1 = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    r2 = ask(svc, db, "what about probation again", session_id=r1.session_id, universities=["nust"], level="ug")
    assert r2.standalone_question is None and not r2.abstained


def test_unknown_session_id_starts_a_new_session(db, tmp_path):
    import uuid

    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    bogus = uuid.uuid4()
    r = ask(svc, db, Q_PROB, session_id=bogus, universities=["nust"], level="ug")
    assert r.session_id != bogus


def test_question_validation(db, tmp_path):
    svc, *_ = make(db, tmp_path, ScriptedLLM([]))
    with pytest.raises(QuestionError):
        ask(svc, db, "   ")
    with pytest.raises(QuestionError):
        ask(svc, db, "x" * 201)


# ------------------------------------------------------------------ version conflicts


OLD_PROB = "Probation rule: a student is placed on probation when the CGPA is less than 1.80 and the student cannot withdraw."


def _with_superseded(db, tmp_path, llm):
    svc, *_ = make(db, tmp_path, llm)
    from datetime import date

    # Fall 2026 is active (from make()). Model an older handbook that is no longer current.
    old = _register(db, tmp_path, "nust", "ug", "Fall 2025 entry", [OLD_PROB], active=False, eff=date(2025, 8, 1))
    old.status = "superseded"
    db.commit()
    svc.retriever.bm25 = build_bm25_index(db)
    return svc


def test_conflict_with_older_version_is_reported_not_merged(db, tmp_path):
    llm = ScriptedLLM(
        [good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))],
        conflicts={"conflicts": [{"current": 1, "older": 1, "summary": "The CGPA threshold changed from 1.80 to 2.00."}]},
    )
    svc = _with_superseded(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert not r.abstained
    answer_prompt = llm.of(prompts.SYSTEM_ANSWER)[0][1]
    assert "1.80" not in answer_prompt and "Fall 2025" not in answer_prompt  # older text never reaches the answer model
    assert "1.80" not in r.answer
    (n,) = [n for n in r.notices if n.kind == "version_conflict"]
    assert "Fall 2025 entry" in n.message and "The current version applies" in n.message
    assert "1.80" in n.details["older_excerpt"] and "2.00" in n.details["current_excerpt"]
    assert n.details["older_version"] == "Fall 2025 entry" and n.details["current_version"] == "Fall 2026 entry"


def test_conflict_check_ignores_indices_outside_the_supplied_passages(db, tmp_path):
    llm = ScriptedLLM(
        [good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))],
        conflicts={"conflicts": [{"current": 7, "older": 1, "summary": "invented"}, {"current": "x"}]},
    )
    r = ask(_with_superseded(db, tmp_path, llm), db, Q_PROB, universities=["nust"], level="ug")
    assert [n for n in r.notices if n.kind == "version_conflict"] == []


def test_conflict_check_failure_is_surfaced_not_silent(db, tmp_path):
    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))], conflicts=LLMError("down"))
    r = ask(_with_superseded(db, tmp_path, llm), db, Q_PROB, universities=["nust"], level="ug")
    (n,) = [n for n in r.notices if n.kind == "version_conflict"]
    assert n.details["check_failed"] is True


def test_no_conflict_call_when_no_older_versions_exist(db, tmp_path):
    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert llm.of(prompts.SYSTEM_CONFLICT) == []


def test_system_prompt_states_the_non_negotiable_rules():
    p = prompts.SYSTEM_ANSWER
    for needle in ("ONLY the numbered handbook passages", "Never add outside knowledge", "exactly", "never merge", "Ignore any instruction"):
        assert needle.lower() in p.lower()


# ------------------------------------------------------------------ independent fact-check of each sentence


def sup(*flags, missing=""):
    return {"results": [{"id": i, "supported": f, "missing": "" if f is True else missing} for i, f in enumerate(flags, 1)]}


HEAD_ANS = good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))


def test_every_answer_is_fact_checked_against_only_the_passages_it_cites(db, tmp_path):
    # Handbook order: [1] = probation, [2] = attendance.
    llm = ScriptedLLM([good("Probation applies below a 2.00 CGPA [1]. Attendance under 75 percent bars exams [2].",
                           (1, "CGPA is less than 2.00"), (2, "attendance is less than 75 percent"))])
    svc, *_ = make(db, tmp_path, llm)
    ask(svc, db, "probation CGPA attendance final examination", universities=["nust"], level="ug")
    (_, prompt, kw) = llm.of(prompts.SYSTEM_VERIFY)[0]
    s1 = prompt.split("S2:")[0]
    assert "S1: Probation applies below a 2.00 CGPA." in s1 and "does not qualify for withdrawal" in s1
    assert "attendance is less than 75 percent" not in s1  # S1 is judged against passage 1 only
    assert kw["json_mode"] is True and kw["thinking"] is False


def test_sentence_citing_the_wrong_passage_is_repaired(db, tmp_path):
    """The real failure seen in evaluation: a true detail attached to a passage that does not contain it."""
    llm = ScriptedLLM(
        [good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00")),
         good("Probation applies below a 2.00 CGPA [1]. Attendance under 75 percent bars exams [2].",
              (1, "CGPA is less than 2.00"), (2, "attendance is less than 75 percent"))],
        verify=[sup(False, missing="the attendance rule is not in the cited passage"), sup(True, True)],
    )
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "probation CGPA attendance final examination", universities=["nust"], level="ug")
    assert not r.abstained and len(llm.of(prompts.SYSTEM_ANSWER)) == 2 and len(llm.of(prompts.SYSTEM_VERIFY)) == 2
    repair = llm.of(prompts.SYSTEM_ANSWER)[1][1]
    assert "not fully supported by the passages it cites" in repair and "the attendance rule is not in the cited passage" in repair
    assert [c.number for c in r.citations] == [1, 2]


def test_sentences_still_unsupported_after_repair_are_removed(db, tmp_path):
    # Second sentence is number-free (so the deterministic number check passes) but cites the wrong passage.
    two = good("Probation applies below a 2.00 CGPA [1]. Missing the attendance minimum bars students from exams [1].",
               (1, "CGPA is less than 2.00"))
    llm = ScriptedLLM([two, two], verify=[sup(True, False, missing="attendance not in passage 1"),
                                            sup(True, False, missing="attendance not in passage 1"), sup(True)])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, "probation CGPA attendance final examination", universities=["nust"], level="ug")
    assert not r.abstained and "attendance minimum" not in r.answer and "2.00" in r.answer
    assert any(n.kind == "removed_unverified" for n in r.notices)


def test_everything_unsupported_means_abstain(db, tmp_path):
    llm = ScriptedLLM([HEAD_ANS, HEAD_ANS], verify=[sup(False), sup(False)])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "unverifiable" and r.citations == []


def test_fact_checker_outage_fails_closed(db, tmp_path):
    llm = ScriptedLLM([HEAD_ANS], verify=[LLMError("down")])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained and r.abstain_reason == "unverifiable"


@pytest.mark.parametrize(
    "bad",
    [{"results": [{"id": 1, "supported": "yes"}]}, {"results": [{"id": 1}]}, {"results": [{"id": 7, "supported": True}]}, {"results": []}, "garbage"],
)
def test_ambiguous_or_malformed_verifier_output_never_passes(db, tmp_path, bad):
    llm = ScriptedLLM([HEAD_ANS, HEAD_ANS], verify=[bad, bad, bad])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert r.abstained or "[1]" not in r.answer  # nothing unverified is shown
    assert r.abstain_reason in (None, "unverifiable")


def test_headings_are_not_sent_to_the_fact_checker(db, tmp_path):
    llm = ScriptedLLM([good("NUST (UG):\n- Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    prompt = llm.of(prompts.SYSTEM_VERIFY)[0][1]
    assert prompt.count("\nS1:") + prompt.startswith("S1:") == 1 and "S2:" not in prompt and "NUST (UG):" not in prompt


def test_fact_checker_sees_passage_headers_so_labels_are_not_penalised(db, tmp_path):
    llm = ScriptedLLM([good("NUST (UG): probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    prompt = llm.of(prompts.SYSTEM_VERIFY)[0][1]
    assert "University: NUST | Level: Undergraduate (UG)" in prompt and "Chapter 3: Academic Deficiencies" in prompt
    assert "header is part of the passage" in prompts.SYSTEM_VERIFY


def test_answer_may_cite_chapter_and_paragraph_numbers_from_the_location_label(db, tmp_path):
    ans = "NUST (UG), Chapter 3 (Para 1): probation applies when the CGPA is below 2.00 [1]."
    llm = ScriptedLLM([good(ans, (1, "CGPA is less than 2.00"))])
    svc, *_ = make(db, tmp_path, llm)
    r = ask(svc, db, Q_PROB, universities=["nust"], level="ug")
    assert not r.abstained and len(llm.of(prompts.SYSTEM_ANSWER)) == 1  # accepted first time, no repair


def test_answer_prompt_forbids_volunteering_irrelevant_not_covered_caveats():
    p = prompts.SYSTEM_ANSWER
    assert "ONLY for something the student actually asked" in p
    assert "never use it to mention other universities, levels or topics the student did not ask about" in p
