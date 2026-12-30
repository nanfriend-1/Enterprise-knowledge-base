"""元信息与设置接口：健康检查、检索/切片参数、角色能力、权限概览。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from .. import jobs
from ..config import settings as env_settings
from ..llm import embedding
from ..llm.client import llm_info, reset_llm
from ..rag import ingest
from ..security import acl
from ..security.rbac import CAPABILITIES, ROLES, resolve_identity
from ..store import db

router = APIRouter(prefix="/api", tags=["meta"])

# 这些参数一变，已有切片与向量就和当前配置不一致了
CHUNK_KEYS = {"chunk_size", "chunk_overlap"}


def _enqueue_reindex(mode: str) -> dict[str, Any]:
    """参数变更后自动补一次索引：切片参数变了要重切，只换向量方案只需重算向量。"""
    active = db.active_task_for("reindex", None)
    if active:
        return active

    async def runner(on_progress):
        chunks_result = None
        if mode == "chunks":
            chunks_result = await ingest.rebuild_all_chunks(
                protect_manual=True, on_progress=on_progress
            )
        vectors_result = await ingest.reindex_embeddings(on_progress=on_progress)
        return {
            "chunks": chunks_result,
            "vectors": vectors_result,
            "total": (chunks_result or {}).get("rebuilt", 0) + vectors_result["chunks"],
        }

    title = "重新切片并重建向量" if mode == "chunks" else "重建向量"
    return jobs.submit("reindex", title, None, runner)


class SettingsPatch(BaseModel):
    top_k: int | None = None
    retrieval_mode: str | None = None
    vector_weight: float | None = None
    keyword_weight: float | None = None
    rerank_mode: str | None = None
    rerank_candidates: int | None = None
    min_score: float | None = None
    no_answer_threshold: float | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    temperature: float | None = None
    max_context_chunks: int | None = None
    llm_mode: str | None = None
    embedding_mode: str | None = None


def roles_payload() -> list[dict[str, Any]]:
    out = []
    for role, meta in ROLES.items():
        out.append(
            {
                "role": role,
                "label": meta["label"],
                "name": meta["name"],
                "department": meta["department"],
                "employee_id": meta["employee_id"],
                "capabilities": CAPABILITIES.get(role, []),
            }
        )
    return out


@router.get("/health")
async def health(
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    role = resolve_identity(x_role, x_department).role if x_role else None
    return {
        "status": "ok",
        "app": env_settings.app_name,
        "version": env_settings.version,
        "llm": llm_info(),
        "embedding": embedding.info(),
        "stats": db.stats(role),
    }


@router.get("/me")
async def me(
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    return resolve_identity(x_role, x_department).to_dict()


@router.get("/departments")
async def departments() -> dict[str, Any]:
    """组织架构部门列表。

    文档可见部门、上传表单、元数据维护统一从这里取，避免前端写死部门名；
    「全公司」是可见范围语义（不限部门），不属于组织单元，因此不在本列表内。
    """
    return {"items": db.list_departments()}


@router.get("/settings")
async def get_settings(
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = resolve_identity(x_role, x_department)
    staff = identity.role in {"admin", "super_admin"}
    return {
        "agent": db.get_settings(),
        "llm": llm_info(),
        "embedding": embedding.info(),
        "roles": roles_payload(),
        "acl_preview": acl.visibility_preview() if staff else [],
    }


@router.put("/settings")
async def update_settings(patch: SettingsPatch, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    if resolve_identity(x_role).role != "super_admin":
        raise HTTPException(status_code=403, detail="只有超级管理员可以修改检索与切分参数")
    data = {k: v for k, v in patch.model_dump().items() if v is not None}
    if data.get("retrieval_mode") not in {None, "hybrid", "keyword", "vector"}:
        data.pop("retrieval_mode", None)
    if data.get("rerank_mode") not in {None, "heuristic", "llm", "off"}:
        data.pop("rerank_mode", None)
    for key in ("vector_weight", "keyword_weight"):
        if key in data:
            data[key] = max(0.0, min(1.0, float(data[key])))
    if "top_k" in data:
        data["top_k"] = max(1, min(20, int(data["top_k"])))
    if "rerank_candidates" in data:
        data["rerank_candidates"] = max(5, min(50, int(data["rerank_candidates"])))
    if "chunk_size" in data:
        data["chunk_size"] = max(200, min(1200, int(data["chunk_size"])))
    if "chunk_overlap" in data:
        data["chunk_overlap"] = max(0, min(200, int(data["chunk_overlap"])))
    if data.get("llm_mode") not in {None, "online", "offline"}:
        data.pop("llm_mode", None)
    if data.get("embedding_mode") not in {None, "embedding", "local"}:
        data.pop("embedding_mode", None)

    before = db.get_settings()
    agent = db.save_settings(data)
    if data.get("llm_mode"):
        reset_llm()
    embedding_switched = bool(
        data.get("embedding_mode") and data["embedding_mode"] != before.get("embedding_mode")
    )
    if embedding_switched:
        # 查询向量缓存按旧模型算的，换方案后立即失效
        embedding.clear_query_cache()

    # 切分参数或向量方案变了，索引必须跟上，否则库里的切片/向量跟当前配置不是一套：
    # 这里直接触发后台任务，不再交给使用者手动点「重建索引」。
    chunk_changed = any(key in data and data[key] != before.get(key) for key in CHUNK_KEYS)
    auto_mode = "chunks" if chunk_changed else ("vectors" if embedding_switched else None)
    auto_task = _enqueue_reindex(auto_mode) if auto_mode else None

    return {
        "agent": agent,
        "llm": llm_info(),
        "embedding": embedding.info(),
        # 兼容旧前端：换向量方案后库里向量仍是旧模型的
        "reindex_required": embedding_switched,
        "auto_reindex": {"mode": auto_mode, "task": auto_task} if auto_mode else None,
    }
