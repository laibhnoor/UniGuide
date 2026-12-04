"""Data-access functions with the document-versioning rules.

Rules enforced here (not left to callers):
- A (university, level, version_label) is unique. Re-registering the identical file is a
  no-op; a DIFFERENT file under an existing label is rejected, never silently replaced.
- New documents start as DRAFT. Only `activate_document` makes one the current version, and
  it supersedes the previously active one in the same transaction.
- A document whose effective date is earlier than the active one's is refused unless forced,
  so an older handbook is never treated as current by accident.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ChatMessage,
    ChatSession,
    ChunkRow,
    Document,
    DocumentStatus,
    Feedback,
    University,
)
from app.ingestion.schemas import Chunk, DocumentInfo


class VersionConflict(Exception):
    """Same university/level/version label already exists with different content."""


class StaleVersion(Exception):
    """Attempt to activate a document older than the currently active one."""


def file_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def get_or_create_university(db: Session, code: str, name: str) -> University:
    uni = db.scalar(select(University).where(University.code == code))
    if uni is None:
        uni = University(code=code, name=name)
        db.add(uni)
        db.flush()
    return uni


def register_document(
    db: Session,
    info: DocumentInfo,
    pdf_path: Path | str,
    chunks: list[Chunk],
    page_count: int,
    university_name: str,
    effective_date: date | None = None,
) -> tuple[Document, bool]:
    """Store a document and its chunks as DRAFT. Returns (document, created)."""
    sha = file_sha256(pdf_path)
    uni = get_or_create_university(db, info.university.value, university_name)
    existing = db.scalar(
        select(Document).where(
            Document.university_id == uni.id,
            Document.level == info.level.value,
            Document.version_label == info.version_label,
        )
    )
    if existing:
        if existing.file_sha256 == sha:
            return existing, False
        raise VersionConflict(
            f"{info.university.value}/{info.level.value} '{info.version_label}' already exists with "
            "different content; use a new version label."
        )

    doc = Document(
        university_id=uni.id,
        level=info.level.value,
        title=info.title,
        version_label=info.version_label,
        effective_date=effective_date,
        status=DocumentStatus.DRAFT.value,
        source_file=info.source_file,
        file_sha256=sha,
        page_count=page_count,
        chunk_count=len(chunks),
    )
    doc.chunks = [
        ChunkRow(
            chunk_id=c.chunk_id,
            ordinal=i,
            chapter_number=c.chapter_number,
            chapter_title=c.chapter_title,
            annex=c.annex,
            section_label=c.section_label,
            pdf_page_start=c.pdf_page_start,
            pdf_page_end=c.pdf_page_end,
            printed_page_start=c.printed_page_start,
            printed_page_end=c.printed_page_end,
            text=c.text,
            word_count=c.word_count,
            content_hash=c.content_hash,
        )
        for i, c in enumerate(chunks)
    ]
    db.add(doc)
    db.flush()
    return doc, True


def get_active_document(db: Session, university_code: str, level: str) -> Document | None:
    return db.scalar(
        select(Document)
        .join(University)
        .where(
            University.code == university_code,
            Document.level == level,
            Document.status == DocumentStatus.ACTIVE.value,
        )
    )


def activate_document(db: Session, document_id: int, force: bool = False) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise LookupError(f"document {document_id} not found")
    if doc.status == DocumentStatus.ACTIVE.value:
        return doc

    current = db.scalar(
        select(Document).where(
            Document.university_id == doc.university_id,
            Document.level == doc.level,
            Document.status == DocumentStatus.ACTIVE.value,
        )
    )
    if current is not None:
        if (
            not force
            and doc.effective_date
            and current.effective_date
            and doc.effective_date < current.effective_date
        ):
            raise StaleVersion(
                f"'{doc.version_label}' (effective {doc.effective_date}) is older than the active "
                f"'{current.version_label}' (effective {current.effective_date})."
            )
        current.status = DocumentStatus.SUPERSEDED.value
        doc.supersedes_id = current.id
        db.flush()  # free the one-active slot before activating the new document

    doc.status = DocumentStatus.ACTIVE.value
    doc.activated_at = datetime.now(timezone.utc)
    db.flush()
    return doc


def list_documents(db: Session) -> list[Document]:
    return list(db.scalars(select(Document).order_by(Document.id)))


# ---- chat sessions -------------------------------------------------------------------------


def create_chat_session(db: Session) -> ChatSession:
    s = ChatSession()
    db.add(s)
    db.flush()
    return s


def add_message(
    db: Session,
    session_id: uuid.UUID,
    role: str,
    content: str,
    *,
    university_filter: str | None = None,
    level_filter: str | None = None,
    citations: list | None = None,
    abstained: bool = False,
) -> ChatMessage:
    m = ChatMessage(
        session_id=session_id,
        role=role,
        content=content,
        university_filter=university_filter,
        level_filter=level_filter,
        citations=citations,
        abstained=abstained,
    )
    db.add(m)
    db.flush()
    return m


def get_history(db: Session, session_id: uuid.UUID, limit: int = 10) -> list[ChatMessage]:
    """Most recent `limit` messages, oldest first (for follow-up question context)."""
    rows = list(
        db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.desc())
            .limit(limit)
        )
    )
    return rows[::-1]


def add_feedback(db: Session, message_id: int, rating: int, comment: str | None = None) -> Feedback:
    msg = db.get(ChatMessage, message_id)
    if msg is None or msg.role != "assistant":
        raise LookupError("feedback can only be attached to an assistant message")
    fb = Feedback(message_id=message_id, rating=rating, comment=comment)
    db.add(fb)
    db.flush()
    return fb


# ---- read helpers for the answering layer ---------------------------------------------------


def list_active_documents(db: Session) -> list[Document]:
    return list(
        db.scalars(
            select(Document)
            .join(University)
            .where(Document.status == DocumentStatus.ACTIVE.value)
            .order_by(University.code, Document.level)
        )
    )


def list_universities(db: Session) -> list[University]:
    return list(db.scalars(select(University).order_by(University.code)))


def get_chat_session(db: Session, session_id: uuid.UUID) -> ChatSession | None:
    return db.get(ChatSession, session_id)
