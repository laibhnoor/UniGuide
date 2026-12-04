from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import repository as repo
from app.db.session import get_db
from app.rag.schemas import ChatRequest, ChatResponse
from app.rag.service import QuestionError, RagService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


def get_service(request: Request) -> RagService:
    return request.app.state.get_service()


def rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    if not request.app.state.limiter.allow(ip):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait a minute and try again.")


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(rate_limit)])
def chat(req: ChatRequest, db: Session = Depends(get_db), service: RagService = Depends(get_service)) -> ChatResponse:
    try:
        return service.answer(db, req)
    except QuestionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:  # never leak internals (or keys) to the public
        logger.exception("chat request failed")
        raise HTTPException(status_code=500, detail="Something went wrong. Please try again.")


class FeedbackRequest(BaseModel):
    message_id: int
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/feedback", status_code=201, dependencies=[Depends(rate_limit)])
def feedback(req: FeedbackRequest, db: Session = Depends(get_db)) -> dict:
    try:
        fb = repo.add_feedback(db, req.message_id, req.rating, req.comment)
    except LookupError:
        raise HTTPException(status_code=404, detail="Answer not found.")
    db.commit()
    return {"id": fb.id}


@router.get("/sources")
def sources(db: Session = Depends(get_db)) -> list[dict]:
    """The handbooks currently being served (active versions only)."""
    return [
        {
            "university": d.university.code, "university_name": d.university.name, "level": d.level,
            "title": d.title, "version": d.version_label,
            "effective_date": d.effective_date.isoformat() if d.effective_date else None,
            "pages": d.page_count,
        }
        for d in repo.list_active_documents(db)
    ]
