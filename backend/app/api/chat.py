"""AI assistant endpoints (spec §5.5 ``POST /api/chat``)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.ai.embeddings import get_embedder
from app.ai.llm import get_llm
from app.api.deps import CurrentUser, SettingsDep, UserDB, rate_limit
from app.chat.orchestrator import answer_question
from app.integrations.providers import ProviderError
from app.models import ChatMessage
from app.telemetry.tracing import start_trace

router = APIRouter(prefix="/api/chat", tags=["chat"])
chat_limit = rate_limit("chat", "chat_rate_limit_per_minute")


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None


def _llm(request: Request):  # noqa: ANN202
    cached = getattr(request.app.state, "llm", None)
    if cached is None:
        cached = request.app.state.llm = get_llm(request.app.state.settings)
    return cached


@router.post("", dependencies=[Depends(chat_limit)])
def chat(body: ChatIn, request: Request, db: UserDB, user: CurrentUser, settings: SettingsDep) -> dict:
    try:
        llm = _llm(request)
    except ProviderError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    with start_trace(
        "chat",
        name="chat.answer",
        user_id=user.user_id,
        question=body.question,
        conversation_id=body.conversation_id,
        provider=llm.name,
    ) as trace:
        try:
            result = answer_question(
                db,
                user.user_id,
                body.question.strip(),
                settings=settings,
                embedder=get_embedder(settings),
                llm=llm,
                conversation_id=body.conversation_id,
            )
        except ProviderError as exc:
            trace.root.fail(str(exc))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"AI provider error: {exc}") from exc
        trace.set(insufficient_evidence=result.insufficient_evidence, citations=len(result.citations))
    # Link the stored assistant message to its trace for later review.
    last = db.scalar(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == result.conversation_id, ChatMessage.role == "assistant")
        .order_by(ChatMessage.created_at.desc())
        .limit(1)
    )
    if last is not None:
        last.attributes = {**last.attributes, "trace_id": trace.trace_id}
    return {
        "answer": result.answer,
        "citations": result.citations,
        "related_entities": result.related_entities,
        "insufficient_evidence": result.insufficient_evidence,
        "conversation_id": str(result.conversation_id),
        "provider": result.provider,
        "model": result.model,
        "trace_id": trace.trace_id,
    }


@router.get("/conversations")
def conversations(db: UserDB) -> dict:
    first = (
        select(
            ChatMessage.conversation_id,
            func.min(ChatMessage.created_at).label("started"),
            func.max(ChatMessage.created_at).label("updated"),
            func.count().label("messages"),
        )
        .group_by(ChatMessage.conversation_id)
        .order_by(func.max(ChatMessage.created_at).desc())
        .limit(50)
    )
    out = []
    for cid, started, updated, n in db.execute(first):
        title = db.scalar(
            select(ChatMessage.content)
            .where(ChatMessage.conversation_id == cid, ChatMessage.role == "user")
            .order_by(ChatMessage.created_at)
            .limit(1)
        )
        out.append(
            {
                "id": str(cid),
                "title": (title or "")[:120],
                "started_at": started.isoformat(),
                "updated_at": updated.isoformat(),
                "messages": n,
            }
        )
    return {"conversations": out}


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: uuid.UUID, db: UserDB) -> dict:
    msgs = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at)
    ).all()
    if not msgs:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return {
        "id": str(conversation_id),
        "messages": [
            {
                "role": m.role,
                "content": m.content,
                "citations": m.citations,
                "insufficient_evidence": m.attributes.get("insufficient_evidence"),
                "trace_id": m.attributes.get("trace_id"),
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }
