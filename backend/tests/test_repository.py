from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import repository as repo
from app.db.models import Document, DocumentStatus
from app.ingestion.schemas import AcademicLevel, Chunk, DocumentInfo, University


def _info(version="Fall 2026 entry", level=AcademicLevel.UG) -> DocumentInfo:
    return DocumentInfo(
        university=University.NUST,
        level=level,
        title="NUST Undergraduate Student Handbook",
        version_label=version,
        source_file="h.pdf",
    )


def _chunks(n=3, prefix="c") -> list[Chunk]:
    return [
        Chunk(
            chunk_id=f"{prefix}:{i:04d}",
            university=University.NUST,
            level=AcademicLevel.UG,
            doc_title="t",
            version_label="v",
            source_file="h.pdf",
            chapter_number=2,
            chapter_title="Scheme",
            section_label=f"Para {i + 1}. Rule",
            pdf_page_start=10 + i,
            pdf_page_end=11 + i,
            printed_page_start=str(6 + i),
            printed_page_end=str(7 + i),
            text=f"text {i}",
            word_count=2,
            content_hash="abc",
        )
        for i in range(n)
    ]


def _pdf(tmp_path, content: bytes, name="h.pdf"):
    p = tmp_path / name
    p.write_bytes(content)
    return p


def _register(db, tmp_path, version="Fall 2026 entry", content=b"one", eff=None, level=AcademicLevel.UG):
    prefix = f"{version}-{content.decode()}"
    return repo.register_document(
        db, _info(version, level), _pdf(tmp_path, content), _chunks(prefix=prefix), 122, "NUST", eff
    )


def test_register_stores_document_and_chunks_with_pages(db, tmp_path):
    doc, created = _register(db, tmp_path)
    db.commit()
    assert created and doc.status == "draft" and doc.chunk_count == 3
    assert [c.ordinal for c in doc.chunks] == [0, 1, 2]
    c = doc.chunks[1]
    assert (c.printed_page_start, c.printed_page_end, c.pdf_page_start) == ("7", "8", 11)
    assert c.section_label == "Para 2. Rule" and c.chapter_number == 2


def test_reregistering_identical_file_is_noop(db, tmp_path):
    d1, c1 = _register(db, tmp_path)
    d2, c2 = _register(db, tmp_path)
    assert c1 and not c2 and d1.id == d2.id
    assert len(repo.list_documents(db)) == 1


def test_different_content_same_version_label_is_rejected(db, tmp_path):
    _register(db, tmp_path, content=b"one")
    with pytest.raises(repo.VersionConflict):
        _register(db, tmp_path, content=b"two")


def test_activate_supersedes_previous_active(db, tmp_path):
    old, _ = _register(db, tmp_path, "Fall 2025 entry", b"a", date(2025, 8, 1))
    new, _ = _register(db, tmp_path, "Fall 2026 entry", b"b", date(2026, 8, 1))
    repo.activate_document(db, old.id)
    assert repo.get_active_document(db, "nust", "ug").id == old.id
    repo.activate_document(db, new.id)
    db.commit()
    assert repo.get_active_document(db, "nust", "ug").id == new.id
    assert db.get(Document, old.id).status == DocumentStatus.SUPERSEDED.value
    assert new.supersedes_id == old.id and new.activated_at is not None


def test_older_document_cannot_replace_newer_active(db, tmp_path):
    new, _ = _register(db, tmp_path, "Fall 2026 entry", b"b", date(2026, 8, 1))
    old, _ = _register(db, tmp_path, "Fall 2025 entry", b"a", date(2025, 8, 1))
    repo.activate_document(db, new.id)
    with pytest.raises(repo.StaleVersion):
        repo.activate_document(db, old.id)
    assert repo.get_active_document(db, "nust", "ug").id == new.id  # unchanged
    repo.activate_document(db, old.id, force=True)  # explicit override works
    assert repo.get_active_document(db, "nust", "ug").id == old.id


def test_active_is_per_university_and_level(db, tmp_path):
    ug, _ = _register(db, tmp_path, "Fall 2026 entry", b"u", level=AcademicLevel.UG)
    pg, _ = _register(db, tmp_path, "Fall 2026 entry", b"p", level=AcademicLevel.PG)
    repo.activate_document(db, ug.id)
    repo.activate_document(db, pg.id)
    assert repo.get_active_document(db, "nust", "ug").id == ug.id
    assert repo.get_active_document(db, "nust", "pg").id == pg.id
    assert repo.get_active_document(db, "uog", "ug") is None


def test_database_itself_rejects_two_active_documents(db, tmp_path):
    a, _ = _register(db, tmp_path, "v1", b"a")
    b, _ = _register(db, tmp_path, "v2", b"b")
    a.status = b.status = "active"
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_chat_history_order_limit_and_feedback(db):
    s = repo.create_chat_session(db)
    for i in range(6):
        repo.add_message(db, s.id, "user" if i % 2 == 0 else "assistant", f"m{i}")
    answer = repo.add_message(
        db, s.id, "assistant", "ans", citations=[{"chunk_id": "c:0001", "printed_page": "7"}], abstained=False
    )
    db.commit()
    hist = repo.get_history(db, s.id, limit=3)
    assert [m.content for m in hist] == ["m4", "m5", "ans"]  # newest 3, oldest first
    assert hist[-1].citations[0]["printed_page"] == "7"

    fb = repo.add_feedback(db, answer.id, -1, "wrong page")
    assert fb.rating == -1
    user_msg = repo.get_history(db, s.id, limit=7)[0]
    with pytest.raises(LookupError):
        repo.add_feedback(db, user_msg.id, 1)


def test_feedback_rating_constrained(db):
    s = repo.create_chat_session(db)
    m = repo.add_message(db, s.id, "assistant", "a")
    with pytest.raises(IntegrityError):
        repo.add_feedback(db, m.id, 5)
    db.rollback()
