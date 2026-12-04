"""
    python -m app.rag.cli ask "When is a student placed on probation?" --university nust --level ug
    python -m app.rag.cli eval            # end-to-end: grounding on 24 questions + abstention on 8
"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.core.config import get_settings
from app.db.session import _factory
from app.main import build_service
from app.rag.evaluate import Report, run_abstention, run_answerable

EVAL = Path("data/eval")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--university", action="append")
    a.add_argument("--level", choices=["ug", "pg"])
    sub.add_parser("eval")
    args = ap.parse_args()

    service = build_service(get_settings())
    with _factory()() as db:
        if args.cmd == "ask":
            out = service.run(db, args.question, [u.lower() for u in args.university] if args.university else None, args.level)
            print(("ABSTAINED (" + str(out.reason) + ")\n" if out.abstained else "") + out.answer)
            for c in out.citations:
                where = c.annex or c.chapter
                print(f"\n[{c.number}] {c.university.upper()} {c.level.upper()} | {c.document}, {c.version} | {where}, {c.section} | p.{c.pages} (pdf {c.pdf_pages})")
                for q in c.quotes:
                    print(f'     "{q}"')
            for n in out.notices:
                print(f"\n[{n.kind}] {n.message}")
            return

        report = Report()
        report.answerable = run_answerable(service, db, EVAL / "retrieval_eval.json") + run_answerable(
            service, db, EVAL / "retrieval_eval_robustness.json"
        )
        report.abstention = run_abstention(service, db, EVAL / "abstention_eval.json")
        print(report.summary())


if __name__ == "__main__":
    main()
