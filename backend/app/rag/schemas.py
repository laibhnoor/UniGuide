"""Public request/response models for the chat API."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)  # the service enforces the configured limit
    session_id: uuid.UUID | None = None  # omit to start a new conversation
    universities: list[str] | None = Field(default=None, description="e.g. ['nust'] or ['nust','uog'] to compare")
    level: Literal["ug", "pg"] | None = None


class Citation(BaseModel):
    """Built from database metadata for passages the answer actually relies on, never from model text."""

    number: int  # matches the [n] markers in the answer
    chunk_id: str
    university: str
    level: str
    document: str  # handbook title
    version: str  # e.g. "Fall 2026 entry"
    effective_date: str | None = None
    chapter: str | None = None  # "Chapter 3: ..." or None for annexes
    annex: str | None = None
    section: str  # e.g. "Para 5. Probation"
    pages: str | None = None  # printed page(s), as the student sees them in the handbook
    pdf_pages: str  # physical PDF page(s), for verification
    quotes: list[str] = Field(default_factory=list)  # verbatim evidence checked against the passage
    excerpt: str  # the full passage text so the citation can be verified


class Notice(BaseModel):
    kind: Literal["missing_source", "version_conflict", "not_covered", "removed_unverified", "sources"]
    message: str
    details: dict = Field(default_factory=dict)


class ChatResponse(BaseModel):
    session_id: uuid.UUID
    message_id: int  # assistant message id, used for feedback
    answer: str
    abstained: bool
    abstain_reason: Literal["no_sources", "low_relevance", "not_in_handbook", "unverifiable", "generation_failed"] | None = None
    citations: list[Citation] = Field(default_factory=list)
    notices: list[Notice] = Field(default_factory=list)
    standalone_question: str | None = None  # the follow-up rewritten to stand alone (transparency)
