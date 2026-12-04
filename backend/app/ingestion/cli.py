"""Chunk a handbook PDF and write JSONL for inspection.

    python -m app.ingestion.cli data/raw/nust/ug/UG-....pdf --university nust --level ug \
        --title "NUST Undergraduate Student Handbook" --version "Fall 2026 entry"
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from app.ingestion.chunker import chunk_document
from app.ingestion.pdf_extractor import extract_pdf
from app.ingestion.schemas import AcademicLevel, DocumentInfo, University


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--university", required=True, choices=[u.value for u in University])
    ap.add_argument("--level", required=True, choices=[l.value for l in AcademicLevel])
    ap.add_argument("--title", required=True)
    ap.add_argument("--version", required=True, help="e.g. 'Fall 2026 entry'")
    ap.add_argument("--out", type=Path, default=Path("data/processed"))
    ap.add_argument("--university-name", help="Full name; required with --persist for a new university")
    ap.add_argument("--effective-date", type=date.fromisoformat, help="YYYY-MM-DD, only if officially stated")
    ap.add_argument("--persist", action="store_true", help="Store document + chunks in PostgreSQL as DRAFT")
    ap.add_argument("--activate", action="store_true", help="With --persist: make this the active version")
    args = ap.parse_args()

    info = DocumentInfo(
        university=University(args.university),
        level=AcademicLevel(args.level),
        title=args.title,
        version_label=args.version,
        source_file=args.pdf.name,
    )
    doc = extract_pdf(args.pdf, info)
    chunks, warnings = chunk_document(doc)
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"{args.university}-{args.level}-chunks.jsonl"
    out.write_text("\n".join(c.model_dump_json() for c in chunks), encoding="utf-8")

    words = [c.word_count for c in chunks]
    print(f"{args.pdf.name}: {doc.page_count} pages -> {len(chunks)} chunks "
          f"(words min/median/max = {min(words)}/{sorted(words)[len(words)//2]}/{max(words)})")
    for w in doc.warnings + warnings:
        print("warning:", w)
    print("wrote", out)

    if args.persist:
        from app.db import repository as repo
        from app.db.session import _factory

        if not args.university_name:
            ap.error("--university-name is required with --persist")
        with _factory()() as db:
            record, created = repo.register_document(
                db, info, args.pdf, chunks, doc.page_count, args.university_name, args.effective_date
            )
            if args.activate:
                repo.activate_document(db, record.id)
            db.commit()
            print(f"document id={record.id} status={record.status} "
                  f"({'created' if created else 'already registered, unchanged'}), {record.chunk_count} chunks")


if __name__ == "__main__":
    main()
