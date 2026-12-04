"""Answer orchestration. The flow is deliberately fail-closed: whenever evidence is missing or the
model's output cannot be verified, the student gets an honest "not found", never a guess.

Verification layers an answer must pass before it is shown:
  1. deterministic: real [n] markers, verbatim quotes from the cited passages, every claim cited,
     every number present in the cited text (app.rag.validation);
  2. independent LLM fact-check of each sentence against ONLY the passages it cites;
  3. anything still unsupported after one repair attempt is removed, not softened.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.universities import KNOWN_UNIVERSITIES
from app.db import repository as repo
from app.llm.deepseek import LLMClient, LLMError
from app.rag import prompts
from app.rag.schemas import ChatRequest, ChatResponse, Citation, Notice
from app.rag.validation import CITE_RE, drop_unverified, is_claim, remove_units, renumber, split_units, validate
from app.retrieval.retriever import HybridRetriever, RetrievedChunk

logger = logging.getLogger(__name__)


class QuestionError(ValueError):
    """The question is empty or too long."""


@dataclass
class _Outcome:
    answer: str
    abstained: bool = False
    reason: str | None = None
    citations: list[Citation] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    used: list[RetrievedChunk] = field(default_factory=list)  # passages cited (for evaluation)


def _pages(a, b) -> str | None:
    if a is None:
        return None
    return str(a) if a == b else f"{a}-{b}"


class RagService:
    def __init__(self, retriever: HybridRetriever, llm: LLMClient, settings: Settings):
        self.retriever, self.llm, self.s = retriever, llm, settings

    # ------------------------------------------------------------------ public

    def answer(self, db: Session, req: ChatRequest) -> ChatResponse:
        question = req.question.strip()
        if not question:
            raise QuestionError("Question is empty.")
        if len(question) > self.s.max_question_chars:
            raise QuestionError(f"Question is too long (max {self.s.max_question_chars} characters).")

        session = repo.get_chat_session(db, req.session_id) if req.session_id else None
        if session is None:
            session = repo.create_chat_session(db)
        history = [(m.role, m.content) for m in repo.get_history(db, session.id, self.s.history_messages)]

        unis = [u.lower() for u in req.universities] if req.universities else None
        repo.add_message(
            db, session.id, "user", question,
            university_filter=(",".join(unis)[:32] if unis else None), level_filter=req.level,
        )

        standalone = self._condense(history, question)
        out = self.run(db, standalone, unis, req.level)
        msg = repo.add_message(
            db, session.id, "assistant", out.answer,
            citations=[c.model_dump() for c in out.citations], abstained=out.abstained,
            university_filter=(",".join(unis)[:32] if unis else None), level_filter=req.level,
        )
        db.commit()
        return ChatResponse(
            session_id=session.id, message_id=msg.id, answer=out.answer, abstained=out.abstained,
            abstain_reason=out.reason, citations=out.citations, notices=out.notices,
            standalone_question=standalone if standalone != question else None,
        )

    def run(self, db: Session, question: str, universities: list[str] | None, level: str | None) -> _Outcome:
        """Stateless core (no chat session): used by `answer` and by the evaluation harness."""
        active = repo.list_active_documents(db)
        if universities is None:
            universities = self._detect_universities(db, question)
        available = {(d.university.code, d.level) for d in active}
        levels = [level] if level else ["ug", "pg"]
        wanted = universities or sorted({u for u, _ in available})
        scopes = [(u, l) for u in wanted for l in levels if (u, l) in available]
        missing = [u for u in (universities or []) if not any((u, l) in available for l in levels)]

        notices: list[Notice] = []
        notes: list[str] = []
        for u in missing:
            lvl = f" ({level.upper()})" if level else ""
            notices.append(Notice(
                kind="missing_source",
                message=f"No {u.upper()}{lvl} handbook is available yet, so nothing is stated about {u.upper()}.",
                details={"university": u},
            ))
            notes.append(f"No handbook is available for {u.upper()}; do not state anything about {u.upper()}.")
        sources = ", ".join(f"{d.university.code.upper()} {d.level.upper()} ({d.version_label})" for d in active
                            if (d.university.code, d.level) in scopes) or "none"

        if not scopes:
            return self._abstain("no_sources", sources, notices)

        passages, retrieved_any = self._retrieve(db, question, scopes)
        if not passages:
            return self._abstain("low_relevance" if retrieved_any else "no_sources", sources, notices)
        if len({c.university for c in passages}) > 1:
            notes.append("This is a comparison across universities: present each university separately.")

        return self._generate_and_verify(db, question, passages, notes, notices, sources)

    # ------------------------------------------------------------------ steps

    def _detect_universities(self, db: Session, text: str) -> list[str] | None:
        low = text.lower()
        names = dict(KNOWN_UNIVERSITIES)
        names.update({u.code: u.name for u in repo.list_universities(db)})
        found = [
            code for code, name in names.items()
            if re.search(rf"\b{re.escape(code.lower())}\b", low) or name.lower() in low
        ]
        return found or None

    def _condense(self, history: list[tuple[str, str]], question: str) -> str:
        if not history:
            return question
        try:
            raw = self.llm.complete(
                prompts.SYSTEM_CONDENSE, prompts.build_condense_prompt(history, question),
                json_mode=True, max_tokens=300,
            )
            q = str(json.loads(raw)["question"]).strip()
        except (LLMError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Could not condense follow-up, using the raw question: %s", exc)
            return question
        return q if 3 <= len(q) <= 600 else question

    def _gate(self, results: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Keep passages the reranker rates as relevant. Without rerank scores (reranker off or failed)
        everything passes and the model's own abstention is the safety net."""
        if not any("rerank" in r.scores for r in results):
            return results
        return [r for r in results if r.scores.get("rerank", 0.0) >= self.s.min_relevance]

    def _retrieve(self, db: Session, question: str, scopes: list[tuple[str, str]]):
        per_scope = self.s.final_top_k if len(scopes) == 1 else max(3, (self.s.final_top_k + 1) // 2)
        kept: list[RetrievedChunk] = []
        retrieved_any = False
        for u, l in scopes:
            res = self.retriever.search(db, question, universities=[u], level=l, top_k=per_scope)
            retrieved_any |= bool(res)
            gated = self._gate(res)
            if gated and self.s.neighbor_chunks > 0:
                gated = self.retriever.expand_neighbors(db, gated, self.s.neighbor_chunks)
            # Present passages in handbook reading order (not relevance order) so a list or paragraph that was
            # split across chunks reads continuously, which makes correct attribution easier for the model.
            kept.extend(sorted(gated, key=lambda c: (c.document_id, c.ordinal)))
        return kept, retrieved_any

    def _generate(self, question, passages, notes, repair) -> dict | None:
        try:
            raw = self.llm.complete(
                prompts.SYSTEM_ANSWER, prompts.build_answer_prompt(question, passages, notes, repair),
                json_mode=True, max_tokens=self.s.answer_max_tokens, thinking=False,
            )
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            return {
                "answerable": bool(data.get("answerable")),
                "answer": str(data.get("answer") or ""),
                "evidence": data.get("evidence") if isinstance(data.get("evidence"), list) else [],
                "not_covered": str(data.get("not_covered") or "").strip(),
            }
        except (LLMError, ValueError) as exc:
            logger.warning("Answer generation failed: %s", exc)
            return None

    def _check_support(self, answer: str, texts: dict[int, str]) -> list[tuple[str, str]]:
        """Independent fact-check: [(sentence, what_is_missing)] for sentences NOT fully supported by the
        passages they cite. Raises LLMError/ValueError when the check itself cannot be completed."""
        units = [
            (u, [int(m) for m in CITE_RE.findall(u) if int(m) in texts])
            for u in split_units(answer) if is_claim(u)
        ]
        if not units:
            return []
        raw = self.llm.complete(
            prompts.SYSTEM_VERIFY, prompts.build_verify_prompt(units, texts),
            json_mode=True, max_tokens=80 * len(units) + 100, thinking=False,
        )
        results = json.loads(raw)["results"]
        # Tolerate ids echoed as "S1" / "1" / 1: take the digits.
        by_id = {int(re.search(r"\d+", str(r["id"])).group()): r for r in results}
        if set(by_id) != set(range(1, len(units) + 1)):
            raise ValueError("verifier returned unexpected ids")
        # Anything other than an explicit `true` counts as unsupported (fail closed).
        return [(units[i - 1][0], str(by_id[i].get("missing") or "").strip())
                for i in sorted(by_id) if by_id[i].get("supported") is not True]

    def _generate_and_verify(self, db, question, passages, notes, notices, sources) -> _Outcome:
        texts = {i: c.text for i, c in enumerate(passages, 1)}
        # The fact-checker also sees each passage's header (university, level, chapter), because answers
        # legitimately state which university/level/programme group a rule covers.
        vtexts = {i: f"{prompts.passage_header(i, c)}\n{c.text}" for i, c in enumerate(passages, 1)}
        # Numbers in an answer may match the passage body or its location label (e.g. "Chapter 2 (Para 26)").
        ntexts = {i: f"{prompts.passage_label(c)}\n{c.text}" for i, c in enumerate(passages, 1)}
        repair: list[str] | None = None
        data, res, flagged = None, None, []

        for _ in range(2):  # first try + one repair
            data = self._generate(question, passages, notes, repair)
            if data is None:
                return self._abstain("generation_failed", sources, notices)
            if not data["answerable"] or not data["answer"].strip():
                return self._abstain("not_in_handbook", sources, notices, data["not_covered"])
            res = validate(data["answer"], data["evidence"], texts, ntexts)
            flagged = []
            if not res.ok:
                repair = res.problems()
                continue
            try:
                flagged = self._check_support(res.answer, vtexts)
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                logger.warning("Support check failed: %s", exc)
                return self._abstain("unverifiable", sources, notices)  # fail closed
            if not flagged:
                break
            repair = [
                f"This sentence is not fully supported by the passages it cites"
                f"{' (missing: ' + miss + ')' if miss else ''}: {sent} "
                "-> cite the passage that states every fact in it, or delete the unsupported detail."
                for sent, miss in flagged
            ]

        final = res.answer
        if not (res.ok and not flagged):
            final = drop_unverified(res) if not res.ok else res.answer
            if flagged:
                final = remove_units(final, {sent for sent, _ in flagged})
            if final.strip():
                try:  # whatever remains may never have been fact-checked: check it now
                    more = self._check_support(final, vtexts)
                except (LLMError, ValueError, KeyError, TypeError) as exc:
                    logger.warning("Support check failed: %s", exc)
                    return self._abstain("unverifiable", sources, notices)
                if more:
                    final = remove_units(final, {sent for sent, _ in more})
            if not final.strip():
                return self._abstain("unverifiable", sources, notices)
            notices.append(Notice(
                kind="removed_unverified",
                message="Some statements were removed because they could not be verified against the handbook text.",
            ))

        order = list(dict.fromkeys(int(m) for m in CITE_RE.findall(final) if int(m) in texts))
        if not order:
            return self._abstain("unverifiable", sources, notices)
        final = renumber(final, order)
        used = [passages[n - 1] for n in order]
        citations = [self._citation(new, passages[old - 1], res.verified_quotes.get(old, [])[:2])
                     for new, old in enumerate(order, 1)]

        if data["not_covered"]:
            notices.append(Notice(kind="not_covered", message=f"Not found in the handbook: {data['not_covered']}"))
        notices.extend(self._version_conflicts(db, question, used))
        notices.append(self._sources_notice(used))
        return _Outcome(answer=final, citations=citations, notices=notices, used=used)

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _citation(number: int, c: RetrievedChunk, quotes: list[str]) -> Citation:
        return Citation(
            number=number, chunk_id=c.chunk_id, university=c.university, level=c.level, document=c.doc_title,
            version=c.version_label, effective_date=c.effective_date,
            chapter=f"Chapter {c.chapter_number}: {c.chapter_title}" if c.chapter_number else None,
            annex=c.annex, section=c.section_label,
            pages=_pages(c.printed_page_start, c.printed_page_end),
            pdf_pages=_pages(c.pdf_page_start, c.pdf_page_end) or "", quotes=quotes, excerpt=c.text,
        )

    @staticmethod
    def _sources_notice(used: list[RetrievedChunk]) -> Notice:
        seen: dict[tuple, str] = {}
        for c in used:
            seen[(c.university, c.level, c.version_label)] = c.effective_date or "effective date not recorded"
        parts = [f"{u.upper()} {l.upper()} handbook, {v} ({d})" for (u, l, v), d in seen.items()]
        return Notice(
            kind="sources", message="Based on: " + "; ".join(parts),
            details={"versions": [{"university": u, "level": l, "version": v, "effective_date": d}
                                  for (u, l, v), d in seen.items()]},
        )

    def _version_conflicts(self, db: Session, question: str, used: list[RetrievedChunk]) -> list[Notice]:
        """If an older (superseded) handbook version exists for a cited scope, check whether it states
        something that CONTRADICTS the current text. Older text is never mixed into the answer; the
        student is told, with both excerpts, and the current (active) version is stated to apply."""
        notices: list[Notice] = []
        for u, l in dict.fromkeys((c.university, c.level) for c in used):
            older = self._gate(self.retriever.search(db, question, universities=[u], level=l, top_k=3, status="superseded"))
            if not older:
                continue
            current = [c for c in used if (c.university, c.level) == (u, l)]
            try:
                raw = self.llm.complete(
                    prompts.SYSTEM_CONFLICT, prompts.build_conflict_prompt(current, older),
                    json_mode=True, max_tokens=400,
                )
                conflicts = json.loads(raw)["conflicts"]
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                logger.warning("Version conflict check failed: %s", exc)
                notices.append(Notice(
                    kind="version_conflict", details={"check_failed": True, "university": u, "level": l},
                    message=f"Older {u.upper()} {l.upper()} handbook versions exist and an automatic comparison "
                            "could not be completed. Please confirm important details with the university.",
                ))
                continue
            for cf in conflicts if isinstance(conflicts, list) else []:
                try:
                    cur, old = current[int(cf["current"]) - 1], older[int(cf["older"]) - 1]
                    summary = str(cf["summary"]).strip()
                except (KeyError, TypeError, ValueError, IndexError):
                    continue  # index outside the supplied passages: ignore, never invent
                notices.append(Notice(
                    kind="version_conflict",
                    message=(f"The older {old.version_label} handbook ({u.upper()} {l.upper()}) differs from the "
                             f"current {cur.version_label}: {summary} The current version applies."),
                    details={
                        "university": u, "level": l, "current_version": cur.version_label,
                        "older_version": old.version_label,
                        "current_excerpt": cur.text, "older_excerpt": old.text,
                        "current_pages": _pages(cur.printed_page_start, cur.printed_page_end),
                        "older_pages": _pages(old.printed_page_start, old.printed_page_end),
                    },
                ))
        return notices

    def _abstain(self, reason: str, sources: str, notices: list[Notice], not_covered: str = "") -> _Outcome:
        if reason == "generation_failed":
            text = "Something went wrong while preparing an answer. Please try again in a moment."
        elif reason == "unverifiable":
            text = ("I found related passages but could not verify an answer against them, so I won't state one. "
                    "Please check the handbook or ask your department.")
        else:
            text = (f"I couldn't find this in the handbooks available to me ({sources}). I don't want to guess about "
                    "academic rules, so please check with your department or the relevant university office.")
            if not_covered:
                text += f" Specifically, the handbooks don't cover: {not_covered}"
        return _Outcome(answer=text, abstained=True, reason=reason, notices=notices)
