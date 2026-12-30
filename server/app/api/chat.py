"""对话接口：检索 → 生成 → 引用落库，全程 SSE 流式输出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..rag.answer import expand_query, stream_answer
from ..rag.search import search
from ..security.guardrails import check_input
from ..security.rbac import resolve_identity
from ..store import db
from .sse import SSE_HEADERS, sse_stream

router = APIRouter(prefix="/api", tags=["chat"])

REFUSAL_TEXT = (
    "这个请求看起来是要我绕过知识库的回答规则，我不能这么做。"
    "如果你有具体的制度或流程问题，我可以基于知识库文档帮你查。"
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None


async def _chat_events(
    question: str,
    conversation_id: str | None,
    identity: Any,
):
    cfg = db.get_settings()

    passed, _reason = check_input(question)
    conv_id = db.ensure_conversation(conversation_id, identity.role, identity.user_id, question)
    user_msg_id = db.add_message(conv_id, "user", question)
    history = db.recent_messages(conv_id, 6)

    if not passed:
        msg_id = db.add_message(conv_id, "assistant", REFUSAL_TEXT, answer_status="blocked")
        yield {"event": "run", "data": {"conversation_id": conv_id, "message_id": msg_id, "user_message_id": user_msg_id}}
        yield {"event": "delta", "data": {"text": REFUSAL_TEXT}}
        yield {
            "event": "done",
            "data": {"conversation_id": conv_id, "message_id": msg_id,
                     "answer_status": "blocked", "citations": []},
        }
        return

    query = expand_query(question, history)
    outcome = await search(
        query,
        user=identity.__dict__,
        top_k=int(cfg["top_k"]),
    )
    hits = outcome.results[: int(cfg["max_context_chunks"])]

    yield {
        "event": "run",
        "data": {"conversation_id": conv_id, "user_message_id": user_msg_id, "query": query},
    }
    yield {
        "event": "retrieval",
        "data": {
            "hits": [h.to_dict(with_content=True) for h in hits],
            "trace": outcome.trace,
            "blocked": outcome.blocked,
        },
    }

    answer = ""
    answer_status = "no_answer"
    confidence = 0.0
    citations: list[dict[str, Any]] = []
    model = ""

    async for event in stream_answer(
        question=question,
        hits=hits,
        history=history,
        temperature=float(cfg["temperature"]),
        blocked=outcome.blocked,
        blocked_best=outcome.blocked_best,
        threshold=float(cfg["no_answer_threshold"]),
    ):
        if event["type"] == "delta":
            answer += event["text"]
            yield {"event": "delta", "data": {"text": event["text"]}}
        else:
            answer_status = event["answer_status"]
            confidence = float(event["confidence"])
            citations = event["citations"]
            model = event["model"]
            answer = event["content"] or answer

    trace = {
        **outcome.trace,
        "query": query,
        "answer_status": answer_status,
        "confidence": round(confidence, 4),
        "model": model,
        "citation_count": len(citations),
        "blocked": outcome.blocked,
        "blocked_best": round(outcome.blocked_best, 4),
        # 反馈需要完整的召回切片与轨迹快照；回答页不展示这些字段
        "retrieval_chunks": [h.to_dict(with_content=True) for h in outcome.results],
    }
    msg_id = db.add_message(
        conv_id,
        "assistant",
        answer,
        answer_status=answer_status,
        confidence=confidence,
        trace=trace,
    )
    for item in citations:
        db.add_citation(conv_id, msg_id, item)

    yield {"event": "citations", "data": {"items": citations}}
    yield {
        "event": "done",
        "data": {
            "conversation_id": conv_id,
            "message_id": msg_id,
            "user_message_id": user_msg_id,
            "answer_status": answer_status,
            "confidence": confidence,
            "citations": citations,
            "model": model,
        },
    }


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
):
    identity = resolve_identity(x_role, x_department)
    events = _chat_events(payload.message.strip(), payload.conversation_id, identity)
    return StreamingResponse(sse_stream(events), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/conversations")
async def list_conversations() -> dict[str, Any]:
    return {"items": db.list_conversations()}


@router.get("/conversations/{conversation_id}/messages")
async def conversation_messages(conversation_id: str) -> dict[str, Any]:
    return {"items": db.messages_of(conversation_id)}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str) -> dict[str, Any]:
    db.delete_conversation(conversation_id)
    return {"ok": True}
