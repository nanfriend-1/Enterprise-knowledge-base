"""反馈接口：按问题类型分流到管理员或超级管理员。

- 内容不准确 -> 超级管理员排查切片 / 检索
- 内容不完善 -> 管理员补充或更新文档
- 超级管理员判定文档缺失 -> 管理员上传补文档 -> 自动回到评测集建用例
- 有用反馈保留做质量观察，不需要处理
"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from ..security.rbac import resolve_identity
from ..store import db

router = APIRouter(prefix="/api/feedback", tags=["feedback"])

Category = Literal["inaccurate", "incomplete", "missing"]
EmployeeCategory = Literal["inaccurate", "incomplete"]


class FeedbackContext(BaseModel):
    confidence: float = 0
    chunks: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    trace: dict[str, Any] = Field(default_factory=dict)
    blocked: int = 0
    blocked_best: float = 0


class FeedbackRequest(BaseModel):
    message_id: str
    rating: Literal["up", "down"]
    reason: str | None = Field(default=None, max_length=2000)
    corrected_answer: str | None = Field(default=None, max_length=2000)
    category: EmployeeCategory | None = None
    context: FeedbackContext | None = None


class FeedbackPatch(BaseModel):
    status: Literal["open", "triaged", "waiting_doc", "waiting_eval", "fixed", "ignored"] | None = None
    note: str | None = Field(default=None, max_length=500)
    # 超级管理员 -> 管理员补充文档；补完后 -> 超级管理员建评测用例
    assigned_role: Literal["admin", "super_admin"] | None = None


class ContentConfirm(BaseModel):
    note: str = Field(default="", max_length=500)


class EvalCaseFromFeedback(BaseModel):
    question: str | None = Field(default=None, min_length=2, max_length=300)
    expected_docs: list[str] = Field(default_factory=list)
    expected_points: list[str] = Field(default_factory=list)
    category: Literal["has_answer", "numeric", "no_answer", "permission"] = "has_answer"


def _require_admin(role: str) -> None:
    if role not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="当前角色没有处理反馈的权限")


def _append_note(base: str | None, addition: str) -> str:
    return ((base or "").strip() + ("\n" if base else "") + addition).strip()[:500]


def _message_context(message: dict[str, Any]) -> dict[str, Any]:
    trace: dict[str, Any] = {}
    if message.get("trace"):
        try:
            trace = json.loads(message["trace"])
        except (TypeError, json.JSONDecodeError):
            trace = {}
    return {
        "confidence": float(message.get("confidence") or trace.get("confidence") or 0),
        "chunks": trace.get("retrieval_chunks", []),
        "citations": db.citations_of(message["id"]),
        "trace": trace,
        "blocked": int(trace.get("blocked") or 0),
        "blocked_best": float(trace.get("blocked_best") or 0),
    }


def _merge_context(message: dict[str, Any], supplied: FeedbackContext | None) -> dict[str, Any]:
    server = _message_context(message)
    if not supplied:
        return server
    return {
        "confidence": supplied.confidence or server["confidence"],
        "chunks": supplied.chunks or server["chunks"],
        "citations": supplied.citations or server["citations"],
        "trace": supplied.trace or server["trace"],
        "blocked": supplied.blocked if supplied.blocked else server["blocked"],
        "blocked_best": supplied.blocked_best or server["blocked_best"],
    }


@router.post("")
async def submit_feedback(
    payload: FeedbackRequest,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = resolve_identity(x_role, x_department)
    message = db.row("SELECT * FROM messages WHERE id=?", (payload.message_id,))
    if not message or message["role"] != "assistant":
        raise HTTPException(status_code=404, detail="回答不存在")

    question = db.row(
        "SELECT content FROM messages WHERE conversation_id=? AND role='user' AND created_at<=? "
        "ORDER BY created_at DESC LIMIT 1",
        (message["conversation_id"], message["created_at"]),
    )
    category = payload.category if payload.rating == "down" else None
    if payload.rating == "down" and category is None:
        category = "inaccurate"
    assigned_role = None
    if category == "incomplete":
        assigned_role = "admin"
    elif category == "inaccurate":
        assigned_role = "super_admin"

    context = _merge_context(message, payload.context)
    fid = db.add_feedback(
        {
            "conversation_id": message["conversation_id"],
            "message_id": payload.message_id,
            "question": (question or {}).get("content", ""),
            "answer": message["content"],
            "user_id": identity.user_id,
            "role": identity.role,
            "rating": payload.rating,
            "reason": payload.reason,
            "corrected_answer": payload.corrected_answer,
            "category": category,
            "assigned_role": assigned_role,
            "snapshot": context,
        }
    )
    return {"id": fid, "ok": True, "assigned_role": assigned_role, "category": category}


@router.get("")
async def list_feedback(
    status: str | None = None,
    rating: str | None = None,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    role = resolve_identity(x_role).role
    _require_admin(role)
    # 管理员只看内容侧待办；超级管理员看全部（有用反馈只读观察）
    return {"items": db.list_feedbacks(status=status, rating=rating, role=role)}


@router.patch("/{feedback_id}")
async def update_feedback(
    feedback_id: str,
    payload: FeedbackPatch,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    role = resolve_identity(x_role).role
    _require_admin(role)
    item = db.get_feedback(feedback_id, role)
    if not item:
        raise HTTPException(status_code=404, detail="反馈不存在")
    if item["rating"] != "down":
        raise HTTPException(status_code=400, detail="有用反馈无需处理")

    if item.get("assigned_role") == "admin":
        # 内容侧由管理员处理；超级管理员可代办（角色是层级关系）
        if payload.assigned_role == "super_admin":
            if item.get("category") != "missing":
                raise HTTPException(status_code=400, detail="只有内容缺失的反馈需要转给超级管理员建评测")
            note = _append_note(payload.note, "管理员已补充文档，转超级管理员生成评测用例")
            db.update_feedback(
                feedback_id,
                "waiting_eval",
                note,
                assigned_role="super_admin",
                content_confirmed=True,
                admin_handled=True,
            )
        elif payload.assigned_role:
            raise HTTPException(status_code=403, detail="内容侧反馈只能转给超级管理员")
        else:
            db.update_feedback(
                feedback_id,
                payload.status,
                payload.note,
                content_confirmed=True,
                admin_handled=payload.status in {"fixed", "ignored"},
            )
    else:
        if role != "super_admin":
            raise HTTPException(status_code=403, detail="这条反馈已转给超级管理员处理")
        if payload.assigned_role == "admin":
            # 文档缺失：转管理员补充文档，上传后自动回流
            note = _append_note(payload.note, "排查结论：文档缺失，转管理员补充文档")
            db.update_feedback(
                feedback_id,
                "waiting_doc",
                note,
                assigned_role="admin",
                category="missing",
            )
        else:
            db.update_feedback(feedback_id, payload.status, payload.note)
    return {"feedback": db.get_feedback(feedback_id, role)}


@router.post("/{feedback_id}/eval-case")
async def create_eval_case(
    feedback_id: str,
    payload: EvalCaseFromFeedback,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    """超级管理员把内容缺失反馈的员工问题沉淀为评测用例。"""
    role = resolve_identity(x_role).role
    if role != "super_admin":
        raise HTTPException(status_code=403, detail="只有超级管理员可以生成评测用例")
    item = db.get_feedback(feedback_id, role)
    if not item:
        raise HTTPException(status_code=404, detail="反馈不存在")
    if item["rating"] != "down" or item.get("category") != "missing":
        raise HTTPException(status_code=400, detail="只有内容缺失反馈可以生成评测用例")
    if item.get("assigned_role") != "super_admin" or item.get("status") != "waiting_eval":
        raise HTTPException(status_code=400, detail="反馈尚未完成补文档，暂不能生成评测用例")
    if not item.get("question"):
        raise HTTPException(status_code=400, detail="反馈缺少员工问题")
    if not payload.expected_docs:
        raise HTTPException(status_code=400, detail="请至少选择一篇期望命中文档")

    case_id = db.add_eval_case(
        (payload.question or item["question"]).strip(),
        payload.expected_docs,
        payload.expected_points,
        payload.category,
    )
    note = _append_note(item.get("note"), f"已生成评测用例：{case_id}")
    db.update_feedback(
        feedback_id,
        "fixed",
        note,
        eval_case_id=case_id,
        admin_handled=True,
    )
    return {"case_id": case_id, "feedback": db.get_feedback(feedback_id, role)}


@router.post("/{feedback_id}/confirm-content")
async def confirm_content(
    feedback_id: str,
    payload: ContentConfirm,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    role = resolve_identity(x_role).role
    if role not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="内容确认由管理员负责")
    item = db.get_feedback(feedback_id, role)
    if not item:
        raise HTTPException(status_code=404, detail="反馈不存在")
    if item.get("assigned_role") != "admin":
        raise HTTPException(status_code=403, detail="这条反馈由超级管理员处理")
    db.confirm_feedback_content(feedback_id, payload.note)
    return {"feedback": db.get_feedback(feedback_id, role)}
