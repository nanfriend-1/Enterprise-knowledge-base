"""知识库接口：集合 / 文档流程 / ACL / 检索调试 / 索引。

角色边界（PRD）：
- 管理员：上传、元数据、文档阅读权限、开启切片、发布/下架
- 超级管理员：集合、解析切分配置、重试失败、重建索引、检索调参、权限审计（不直接改 ACL）
- 普通员工：只读已发布且 ACL 允许的文档
"""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError

from ..config import UPLOAD_DIR
from .. import jobs
from ..rag import chunk_edit, ingest
from ..rag.embedding_check import check_compatibility
from ..rag.page_image import render_pdf_crop
from ..rag.search import search
from ..security import acl
from ..security.rbac import resolve_identity
from ..store import db

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

SECURITY_LEVELS = {"public", "internal", "confidential"}
SUPPORTED = {".md", ".txt", ".pdf", ".docx"}
MAX_UPLOAD_EVAL_CASES = 20


class UploadEvalCase(BaseModel):
    question: str = Field(min_length=2, max_length=300)
    expected_points: list[str] = Field(default_factory=list)
    category: Literal["has_answer", "numeric", "no_answer", "permission"] = "has_answer"


def _parse_upload_eval_cases(raw: str | None) -> list[UploadEvalCase]:
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="测试用例格式错误，应为 JSON 数组") from exc
    if not isinstance(payload, list):
        raise HTTPException(status_code=400, detail="测试用例格式错误，应为 JSON 数组")
    if len(payload) > MAX_UPLOAD_EVAL_CASES:
        raise HTTPException(status_code=400, detail=f"一次最多同步 {MAX_UPLOAD_EVAL_CASES} 条测试用例")
    cases: list[UploadEvalCase] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"第 {index} 条测试用例格式错误")
        try:
            case = UploadEvalCase.model_validate(item)
        except ValidationError as exc:
            first = exc.errors()[0]
            raise HTTPException(
                status_code=400,
                detail=f"第 {index} 条测试用例不合法：{first.get('msg', '请检查问题与答案要点')}",
            ) from exc
        question = case.question.strip()
        if len(question) < 2:
            raise HTTPException(status_code=400, detail=f"第 {index} 条测试用例的问题至少 2 个字")
        cases.append(
            UploadEvalCase(
                question=question,
                expected_points=[point.strip() for point in case.expected_points if point.strip()],
                category=case.category,
            )
        )
    return cases


def _identity(role: str | None, department: str | None = None):
    return resolve_identity(role, department)


def _require_hr(role: str) -> None:
    # 文档与内容 owner 是管理员；超级管理员继承管理员能力
    if role not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="只有管理员可以执行该操作")


def _require_kb(role: str) -> None:
    if role != "super_admin":
        raise HTTPException(status_code=403, detail="只有超级管理员可以执行该操作")


def _require_staff(role: str) -> None:
    if role not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="当前角色没有该操作的权限")


class CollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    description: str = ""


class DocPatch(BaseModel):
    title: str | None = None
    collection: str | None = None
    version: str | None = None
    effective_date: str | None = None
    department: str | None = None
    security_level: Literal["public", "internal", "confidential"] | None = None
    # 权威度 0-100：只影响检索排序时的微调，不改可见范围
    authority: int | None = Field(default=None, ge=0, le=100)


class AclRule(BaseModel):
    subject_type: Literal["role", "department", "user"]
    subject_value: str
    effect: Literal["allow", "deny"] = "allow"


class AclRequest(BaseModel):
    rules: list[AclRule] = Field(default_factory=list)


class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    mode: str = "hybrid"
    collection_id: str | None = None


class ReindexRequest(BaseModel):
    """重建索引分两种动作，别再让「重建索引」既重切又重算向量。

    - vectors：只重算向量，切片与人工修正原样保留（换模型后的默认动作）
    - chunks ：按当前切片参数重切，默认跳过含人工修正的文档
    """

    mode: Literal["vectors", "chunks"] = "vectors"
    protect_manual: bool = True


# ---------------------------------------------------------------- collections
@router.get("/collections")
async def list_collections(x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _require_staff(_identity(x_role).role)
    return {"items": db.list_collections()}


@router.post("/collections")
async def create_collection(payload: CollectionRequest, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _require_kb(_identity(x_role).role)
    if db.collection_by_name(payload.name):
        raise HTTPException(status_code=409, detail="同名集合已存在")
    return {"collection": db.create_collection(payload.name, payload.description)}


# ---------------------------------------------------------------- documents
@router.get("/docs")
async def list_docs(
    collection_id: str | None = None,
    status: str | None = None,
    include_superseded: bool = True,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _identity(x_role, x_department)
    items = db.list_documents(collection_id, include_superseded, status=status)
    if identity.role in {"admin", "super_admin"}:
        return {"items": items}
    rules = acl.rules_by_doc()
    visible = [doc for doc in items if acl.can_read(doc, identity.to_dict(), rules.get(doc["id"], []))]
    return {"items": visible}


@router.post("/docs")
async def upload_doc(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    collection: str = Form(default=""),
    version: str = Form(default="v1.0"),
    effective_date: str = Form(default=""),
    department: str = Form(default="全公司"),
    security_level: str = Form(default="internal"),
    feedback_id: str | None = Form(default=None),
    eval_cases: str | None = Form(default=None),
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_hr(identity.role)
    if security_level not in SECURITY_LEVELS:
        raise HTTPException(status_code=400, detail="密级必须是 public / internal / confidential")
    if not (collection or "").strip():
        raise HTTPException(status_code=400, detail="请先选择集合；集合由超级管理员在「集合」页创建")
    if not db.collection_by_name(collection):
        raise HTTPException(status_code=400, detail="集合不存在；集合由超级管理员创建")

    feedback = None
    if feedback_id:
        feedback = db.get_feedback(feedback_id, identity.role)
        if not feedback:
            raise HTTPException(status_code=404, detail="关联反馈不存在")
        if (
            feedback.get("rating") != "down"
            or feedback.get("category") != "missing"
            or feedback.get("assigned_role") != "admin"
        ):
            raise HTTPException(status_code=400, detail="该反馈不是待补充文档的内容缺失反馈")

    upload_cases = _parse_upload_eval_cases(eval_cases)
    if not feedback_id and not upload_cases:
        raise HTTPException(status_code=400, detail="上传文档需同步至少 1 条测试用例，供评测使用")

    suffix = Path(file.filename or "doc.txt").suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(status_code=400, detail=f"暂不支持 {suffix}，请上传 {' / '.join(sorted(SUPPORTED))}")
    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 10MB")

    doc_title = (title or Path(file.filename or "").stem or "未命名文档").strip()
    doc_version = (version or "v1.0").strip()
    existing = db.document_by_title_version(doc_title, doc_version)
    if existing and existing.get("status") not in {"superseded", "archived"}:
        raise HTTPException(status_code=409, detail="同标题同版本已存在，请换一个版本号或先处理已有文档")

    target = UPLOAD_DIR / f"{db.new_id('file')}{suffix}"
    target.write_bytes(raw)
    doc = await ingest.create_draft(
        target,
        title=doc_title,
        collection=collection or "",
        version=doc_version,
        effective_date=effective_date or date.today().isoformat(),
        department=department or "全公司",
        security_level=security_level,
    )
    # 上传表单里的「可见部门 + 密级」本身就是文档阅读权限，落库即生效：
    # 提交成功后可以直接开启切片与向量化，不必再单独走一遍「设置阅读权限」。
    db.update_document(doc["id"], {"acl_configured": 1})
    doc = db.get_document(doc["id"]) or doc
    if feedback_id:
        # 内容缺失反馈的补文档：上传即完成权限、切片和发布，随后回流超级管理员建评测
        db.update_document(doc["id"], {"acl_configured": 1})
        doc = await ingest.process_document(doc["id"])
        doc = ingest.publish_document(doc["id"])
        note = f"已补充文档《{doc_title}》并发布，转超级管理员生成评测用例"
        db.update_feedback(
            feedback_id,
            "waiting_eval",
            note,
            assigned_role="super_admin",
            content_confirmed=True,
            admin_handled=True,
            document_id=doc["id"],
        )
        return {"document": doc, "feedback": db.get_feedback(feedback_id, identity.role)}

    # 正常上传：随文档同步的测试用例自动进入评测集，期望文档固定为本文档
    saved_cases = [
        {
            "id": db.add_eval_case(case.question, [doc_title], case.expected_points, case.category),
            "question": case.question,
        }
        for case in upload_cases
    ]
    return {"document": doc, "eval_cases": saved_cases}


@router.patch("/docs/{doc_id}")
async def patch_doc(doc_id: str, payload: DocPatch, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_hr(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    fields: dict[str, Any] = {}
    if payload.title:
        fields["title"] = payload.title.strip()
    if payload.version:
        fields["version"] = payload.version.strip()
    if payload.effective_date:
        fields["effective_date"] = payload.effective_date
    if payload.department:
        fields["department"] = payload.department
        # 可见部门就是文档级阅读权限的默认范围
        fields["acl_configured"] = 1
    if payload.security_level:
        fields["security_level"] = payload.security_level
    if payload.authority is not None:
        fields["authority"] = payload.authority
    if payload.collection:
        collection = db.collection_by_name(payload.collection)
        if not collection:
            raise HTTPException(status_code=400, detail="集合不存在；集合由超级管理员创建")
        fields["collection_id"] = collection["id"]

    # 元数据（标题 / 版本 / 生效日期 / 集合 / 部门 / 密级 / 权威度）都不改变切片内容，
    # 只影响展示口径或权限，所以这里一律不触发重新切片与重新向量化；
    # 标题变化会让 FTS 的 title 列跟着更新（update_document 内处理），检索立即生效。
    db.update_document(doc_id, fields)
    return {"document": db.get_document(doc_id), "requires_reprocess": False}


@router.delete("/docs/{doc_id}")
async def delete_doc(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_hr(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if doc["status"] == "published":
        raise HTTPException(status_code=400, detail="已发布文档请先下架，再删除")
    if doc.get("file_path"):
        Path(doc["file_path"]).unlink(missing_ok=True)
    db.delete_document(doc_id)
    return {"ok": True}


@router.get("/docs/{doc_id}/chunks")
async def doc_chunks(
    doc_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    identity = _identity(x_role, x_department)
    if not acl.can_view_content(doc, identity.to_dict(), db.acl_rules(doc_id)):
        raise HTTPException(status_code=403, detail="没有该文档的内容访问权限")
    return {"items": db.chunks_of(doc_id)}


@router.get("/docs/{doc_id}/source")
async def doc_source(
    doc_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    """文档详情：返回元信息与 Markdown 原文；切片只对管理员 / 超级管理员返回。

    权限用「内容预览」口径：管理员可预览未上架文档；普通员工需文档已上架。
    员工只看得到完整原文，切片结构属于后台加工产物，不下发。
    """
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    identity = _identity(x_role, x_department)
    rules = db.acl_rules(doc_id)
    if not acl.can_view_content(doc, identity.to_dict(), rules):
        raise HTTPException(status_code=403, detail="该文档未上架，仅 管理员可查看内容")

    view = {k: v for k, v in doc.items() if k not in {"file_path", "content_md"}}
    view["can_view"] = True

    markdown = (doc.get("content_md") or "").strip()
    if not markdown:
        # 老数据兜底：重新解析原文件，失败再用切片拼回，并回写避免下次再算
        markdown = ingest.rebuild_source_markdown(doc_id)

    if identity.role == "employee":
        items: list[dict[str, Any]] = []
    else:
        # 老数据没有原文区间时按需补一次，前端才能把切片高亮到原文
        ingest.ensure_offsets(doc_id)
        items = db.chunks_of(doc_id)

    return {
        "document": view,
        "markdown": markdown,
        "items": items,
    }


@router.get("/docs/{doc_id}/pages/{page_no}/citation-image")
async def citation_image(
    doc_id: str,
    page_no: int,
    chunk_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    """引用原文截图：按切片正文在 PDF 页面上定位，返回裁剪后的 base64 PNG。

    权限与「查看原文」一致；非 PDF、扫描件、定位失败时返回空 image，
    前端自动回退到纯文本引用，不报错。
    """
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    identity = _identity(x_role, x_department)
    if not acl.can_view_content(doc, identity.to_dict(), db.acl_rules(doc_id)):
        raise HTTPException(status_code=403, detail="没有该文档的内容访问权限")

    chunk = db.chunk_full(chunk_id)
    if not chunk or chunk["document_id"] != doc_id:
        raise HTTPException(status_code=404, detail="切片不存在")

    image_b64 = None
    if doc.get("file_path") and (doc.get("source_type") == "pdf"):
        data = await asyncio.to_thread(
            render_pdf_crop, doc["file_path"], page_no, chunk["content"]
        )
        if data:
            image_b64 = base64.b64encode(data).decode("ascii")

    return {
        "image": f"data:image/png;base64,{image_b64}" if image_b64 else None,
        "page_no": page_no,
        "source_type": doc.get("source_type"),
    }


@router.get("/docs/{doc_id}/versions")
async def doc_versions(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _require_staff(_identity(x_role).role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"items": db.document_versions(doc["title"])}


# ---------------------------------------------------------------- 切片人工修正
class ChunkEditBody(BaseModel):
    content: str = Field(min_length=1)


class ChunkSplitBody(BaseModel):
    offset: int = Field(ge=1)


class ChunkFlagsBody(BaseModel):
    locked: bool | None = None
    excluded: bool | None = None


def _editable_doc(doc_id: str, x_role: str | None, x_department: str | None) -> tuple[dict, Any]:
    """修正切片的准入：管理员及以上角色，且能预览该文档内容。"""
    identity = _identity(x_role, x_department)
    _require_staff(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if not acl.can_view_content(doc, identity.to_dict(), db.acl_rules(doc_id)):
        raise HTTPException(status_code=403, detail="该文档未上架，仅 管理员可查看内容")
    if not doc.get("chunk_count"):
        raise HTTPException(status_code=400, detail="该文档还没有切片")
    return doc, identity


@router.put("/docs/{doc_id}/chunks/{chunk_id}")
async def edit_chunk(
    doc_id: str,
    chunk_id: str,
    body: ChunkEditBody,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    doc, identity = _editable_doc(doc_id, x_role, x_department)
    try:
        item = await chunk_edit.edit_chunk(doc_id, chunk_id, body.content, identity, doc)
    except chunk_edit.ChunkEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@router.post("/docs/{doc_id}/chunks/{chunk_id}/merge")
async def merge_chunk(
    doc_id: str,
    chunk_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    """与上一片合并（不传参数，固定向上一片合并，便于前端一键操作）。"""
    doc, identity = _editable_doc(doc_id, x_role, x_department)
    try:
        item = await chunk_edit.merge_prev(doc_id, chunk_id, identity, doc)
    except chunk_edit.ChunkEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@router.post("/docs/{doc_id}/chunks/{chunk_id}/split")
async def split_chunk(
    doc_id: str,
    chunk_id: str,
    body: ChunkSplitBody,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    doc, identity = _editable_doc(doc_id, x_role, x_department)
    try:
        item = await chunk_edit.split_chunk(doc_id, chunk_id, body.offset, identity, doc)
    except chunk_edit.ChunkEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@router.patch("/docs/{doc_id}/chunks/{chunk_id}")
async def patch_chunk(
    doc_id: str,
    chunk_id: str,
    body: ChunkFlagsBody,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    doc, identity = _editable_doc(doc_id, x_role, x_department)
    try:
        item = await chunk_edit.set_flags(
            doc_id, chunk_id, identity, locked=body.locked, excluded=body.excluded
        )
    except chunk_edit.ChunkEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@router.get("/docs/{doc_id}/chunk-revisions")
async def chunk_revisions(
    doc_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    _editable_doc(doc_id, x_role, x_department)
    return {"items": db.list_chunk_revisions(doc_id)}


@router.get("/chunks/{chunk_id}")
async def chunk_detail(
    chunk_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _identity(x_role, x_department)
    item = db.chunk_detail(chunk_id)
    if not item:
        raise HTTPException(status_code=404, detail="切片不存在")
    doc = db.get_document(item["document_id"])
    if not doc or not acl.can_view_content(doc, identity.to_dict(), db.acl_rules(item["document_id"])):
        raise HTTPException(status_code=403, detail="没有该片段的访问权限")
    return {"chunk": item}


# ---------------------------------------------------------------- ACL
@router.get("/docs/{doc_id}/acl")
async def get_acl(
    doc_id: str,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _identity(x_role, x_department)
    _require_staff(identity.role)
    if not db.get_document(doc_id):
        raise HTTPException(status_code=404, detail="文档不存在")
    return {
        "rules": db.acl_rules(doc_id),
        "current": acl.document_view(doc_id, identity.to_dict()),
    }


@router.put("/docs/{doc_id}/acl")
async def put_acl(doc_id: str, payload: AclRequest, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_hr(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    db.replace_acl(doc_id, [rule.model_dump() for rule in payload.rules])
    db.set_acl_configured(doc_id, True)
    if doc["status"] == "draft":
        db.update_document(doc_id, {"status": "pending"})
    return {"rules": db.acl_rules(doc_id), "document": db.get_document(doc_id)}


@router.get("/acl/preview")
async def acl_preview(x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _require_staff(_identity(x_role).role)
    return {"items": acl.visibility_preview()}


# ---------------------------------------------------------------- document pipeline
def _task_payload(task: dict[str, Any]) -> dict[str, Any]:
    return {"task": task}


def _enqueue(kind: str, title: str, doc_id: str, runner) -> dict[str, Any]:
    active = db.active_task_for(kind, doc_id)
    if active:
        return active
    return jobs.submit(kind, title, doc_id, runner)


@router.post("/docs/{doc_id}/process")
async def process_doc(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    """开启切片：立即返回任务，前端轮询进度，不再让请求等整条流水线。"""
    identity = _identity(x_role)
    _require_hr(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if not doc.get("acl_configured"):
        raise HTTPException(status_code=400, detail="请先保存文档阅读权限，再开启切片及后续流程")
    if doc["status"] not in {"draft", "pending"}:
        raise HTTPException(status_code=400, detail="当前状态不能开启切片；失败任务请由超级管理员重试")
    task = _enqueue(
        "process",
        f"切片与向量化：{doc['title']}",
        doc_id,
        lambda on_progress: ingest.process_document(doc_id, on_progress),
    )
    return _task_payload(task)


@router.post("/docs/{doc_id}/retry")
async def retry_doc(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_kb(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if doc["status"] != "failed":
        raise HTTPException(status_code=400, detail="只有失败任务可以重试")
    task = _enqueue(
        "retry",
        f"重试处理：{doc['title']}",
        doc_id,
        lambda on_progress: ingest.process_document(doc_id, on_progress),
    )
    return _task_payload(task)


@router.post("/docs/{doc_id}/publish")
async def publish_doc(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_hr(identity.role)
    try:
        result = ingest.publish_document(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"document": result}


@router.post("/docs/{doc_id}/unpublish")
async def unpublish_doc(doc_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    identity = _identity(x_role)
    _require_staff(identity.role)
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if doc["status"] != "published":
        raise HTTPException(status_code=400, detail="只有已发布文档可以下架")
    db.update_document(doc_id, {"status": "archived"})
    return {"document": db.get_document(doc_id)}


# ---------------------------------------------------------------- search / index
@router.post("/search")
async def debug_search(
    payload: SearchRequest,
    x_role: str | None = Header(default=None),
    x_department: str | None = Header(default=None),
) -> dict[str, Any]:
    identity = _identity(x_role, x_department)
    _require_kb(identity.role)
    outcome = await search(
        payload.query,
        user=identity.to_dict(),
        top_k=payload.top_k,
        mode=payload.mode,
        collection_id=payload.collection_id or None,
    )
    cfg = db.get_settings()
    return {
        "items": [h.to_dict() for h in outcome.results],
        "trace": outcome.trace,
        "blocked": outcome.blocked,
        "blocked_best": outcome.blocked_best,
        # 检索测试页要展示「这一枪是用什么参数打的」，避免看完分数还得回设置页对照
        "params": {
            "top_k": payload.top_k or int(cfg["top_k"]),
            "mode": outcome.mode,
            "keyword_weight": float(cfg["keyword_weight"]),
            "vector_weight": float(cfg["vector_weight"]),
            "rerank_mode": outcome.trace.get("rerank_mode"),
            "rerank_candidates": int(cfg["rerank_candidates"]),
            "min_score": float(cfg["min_score"]),
            "no_answer_threshold": float(cfg["no_answer_threshold"]),
            "authority_boost": float(cfg.get("authority_boost") or 0),
            "keyword_columns": {"title": 8.0, "section": 4.0, "content": 1.0},
        },
    }


@router.get("/reindex/preview")
async def reindex_preview(x_role: str | None = Header(default=None)) -> dict[str, Any]:
    """重切前看清单：谁会重切、谁因人工修正被跳过、谁的原始文件丢了。"""
    _require_kb(_identity(x_role).role)
    return {**ingest.rebuild_preview(), "embedding": db.embedding_stats()}


@router.post("/reindex")
async def reindex(
    payload: ReindexRequest | None = None,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    """两种重建动作合成一个任务队列，前端拿 task_id 轮询进度。"""
    _require_kb(_identity(x_role).role)
    body = payload or ReindexRequest()

    async def runner(on_progress):
        chunks_result = None
        if body.mode == "chunks":
            chunks_result = await ingest.rebuild_all_chunks(
                protect_manual=body.protect_manual, on_progress=on_progress
            )
        vectors_result = await ingest.reindex_embeddings(on_progress=on_progress)
        return {
            "chunks": chunks_result,
            "vectors": vectors_result,
            "total": (chunks_result or {}).get("rebuilt", 0) + vectors_result["chunks"],
        }

    title = "重新切片并重建向量" if body.mode == "chunks" else "重建向量"
    task = _enqueue("reindex", title, None, runner)
    return _task_payload(task)


@router.get("/tasks")
async def list_tasks(
    active: bool = False,
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_staff(_identity(x_role).role)
    return {"items": db.list_tasks(active_only=active)}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, x_role: str | None = Header(default=None)) -> dict[str, Any]:
    _require_staff(_identity(x_role).role)
    task = db.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"task": task}


@router.get("/embedding/check")
async def embedding_check(
    mode: Literal["embedding", "local"] = "embedding",
    x_role: str | None = Header(default=None),
) -> dict[str, Any]:
    """换向量方案前的兼容性抽样：维度是否一致、新旧向量平均相似度。"""
    _require_kb(_identity(x_role).role)
    return await check_compatibility(mode)
