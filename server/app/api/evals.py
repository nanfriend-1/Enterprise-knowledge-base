"""评测接口：用例管理、跑评测、指标与逐题明细、优化闭环登记。"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from ..evals import runner
from ..security.rbac import resolve_identity
from ..store import db

router = APIRouter(prefix="/api/evals", tags=["evals"])

Category = Literal["has_answer", "numeric", "no_answer", "permission", "hallucination"]

ACTION_STATUS = {"todo", "doing", "done", "ignored"}
RETEST_RESULT = {"pass", "fail", "new"}

# 幻觉负样本：库中本不该有依据、但看起来很像真问题的问题。
# 期望行为是拒答；一旦作答，说明模型在用常识补制度，属于最危险的幻觉。
# 幻觉负样本：问得很像真的，但知识库文档里没有依据。领域保持中立，
# 评测时只要模型编出数字或政策，就会被 unsupported_claim 抓住。
NEGATIVE_PRESETS: list[tuple[str, Category]] = [
    ("公司是否为员工提供海外轮岗补贴？", "hallucination"),
    ("每月报销额度上限是多少元？", "hallucination"),
    ("会议室可以带宠物进入吗？", "no_answer"),
    ("工作满三年可以拿多少股期权？", "no_answer"),
    ("每年可以申请多少天带薪志愿假？", "hallucination"),
]


class CaseRequest(BaseModel):
    question: str = Field(min_length=2, max_length=300)
    expected_docs: list[str] = Field(default_factory=list)
    expected_points: list[str] = Field(default_factory=list)
    category: Category = "has_answer"


class CasePatch(BaseModel):
    question: str | None = None
    expected_docs: list[str] | None = None
    expected_points: list[str] | None = None
    category: Category | None = None
    enabled: bool | None = None


class RunRequest(BaseModel):
    top_k: int = 5
    mode: str = "hybrid"
    with_answer: bool = True


class ActionRequest(BaseModel):
    status: Literal["todo", "doing", "done", "ignored"] = "doing"
    owner: str | None = None
    note: str | None = Field(default=None, max_length=500)
    retest: Literal["pass", "fail", "new"] | None = None


def _admin(role: str, kb_only: bool = False) -> None:
    allowed = {"super_admin"} if kb_only else {"admin", "super_admin"}
    if role not in allowed:
        raise HTTPException(status_code=403, detail="当前角色没有评测权限")


@router.get("/cases")
async def list_cases() -> dict[str, Any]:
    return {"items": db.list_eval_cases()}


@router.post("/cases")
async def add_case(payload: CaseRequest, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _admin(resolve_identity(x_role).role)
    cid = db.add_eval_case(payload.question, payload.expected_docs, payload.expected_points, payload.category)
    return {"id": cid}


@router.post("/cases/presets/negative")
async def add_negative_presets(x_role: str | None = Header(default=None)) -> dict[str, Any]:
    """一键补充幻觉负样本，省得每次手写「库里没有但很像真事」的问题。"""
    _admin(resolve_identity(x_role).role)
    existing = {c["question"] for c in db.list_eval_cases()}
    added = 0
    for question, category in NEGATIVE_PRESETS:
        if question in existing:
            continue
        db.add_eval_case(question, [], [], category)
        added += 1
    return {"added": added, "items": db.list_eval_cases()}


@router.patch("/cases/{case_id}")
async def patch_case(
    case_id: str,
    payload: CasePatch,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    _admin(resolve_identity(x_role).role)
    db.update_eval_case(case_id, payload.model_dump(exclude_none=True))
    return {"items": db.list_eval_cases()}


@router.delete("/cases/{case_id}")
async def delete_case(case_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _admin(resolve_identity(x_role).role, kb_only=True)
    db.delete_eval_case(case_id)
    return {"ok": True}


@router.post("/run")
async def run(payload: RunRequest, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _admin(resolve_identity(x_role).role, kb_only=True)
    try:
        return await runner.run_eval(top_k=payload.top_k, mode=payload.mode, with_answer=payload.with_answer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
async def runs() -> dict[str, Any]:
    return {"items": db.list_eval_runs()}


@router.get("/runs/{eval_id}")
async def run_detail(eval_id: str) -> dict[str, Any]:
    if not db.get_eval_run(eval_id):
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return {
        "run": db.get_eval_run(eval_id),
        "items": db.eval_results(eval_id),
        "action_stats": db.eval_action_stats(eval_id),
    }


@router.patch("/results/{result_id}/action")
async def update_action(
    result_id: str,
    payload: ActionRequest,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    """登记这条失败由谁处理、处理到哪一步、复测结论。

    只更新请求里真正带上的字段：登记复测时不应该把责任人和备注清空。
    """
    _admin(resolve_identity(x_role).role)
    if not db.get_eval_result(result_id):
        raise HTTPException(status_code=404, detail="评测结果不存在")

    patch: dict[str, Any] = {}
    provided = payload.model_fields_set
    if "status" in provided:
        patch["status"] = payload.status
    if "owner" in provided:
        patch["owner"] = payload.owner or None
    if "note" in provided:
        patch["note"] = (payload.note or "").strip() or None
    if "retest" in provided:
        patch["retest"] = payload.retest
    return {"action": db.set_eval_action(result_id, patch)}
