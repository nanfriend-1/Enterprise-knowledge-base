"""切片人工修正：合并、拆分、编辑、排除、锁定。

为什么放在 rag 层而不是接口层
----------------------------
一次修正会同时牵动三处数据：切片行（内容/偏移/标记）、FTS 行、向量；
还要留一条修订记录。接口只做参数校验与权限判断，全部改库动作集中在这里。

约定
----
- 原文（documents.content_md）永不被修改，只改切片内容，因此可视化里
  「原文不动、切片被纠正」是可以直接看出来的。
- 排除（excluded）只让切片不参与检索，原文高亮和切片列表仍保留，方便再恢复。
- 锁定（locked）只做「人工已确认」的标记，重新切片仍会覆盖，前端会提示。
"""

from __future__ import annotations

import json

from ..store import db
from ..llm.embedding import embed_batch
from .locate import locate_text
from .text import token_string

MIN_PART = 4  # 拆分要求每段至少这么长，避免拆出无意义的碎片


class ChunkEditError(Exception):
    """可直接展示给用户的操作失败原因。"""


def _operator(identity) -> str:
    return f"{identity.name}({identity.role_label})"


def _tokens(section: str, content: str) -> str:
    return token_string(f"{section}\n{content}")


async def _embed_fields(section: str, content: str) -> dict:
    """人工改写后重算向量，同时记下真实模型与维度，便于换模型时判断兼容性。"""
    batch = await embed_batch([f"{section}\n{content}"])
    if not batch:
        return {"embedding": None, "embedding_model": None, "embedding_dim": None}
    return {
        "embedding": json.dumps(batch.vectors[0]),
        "embedding_model": batch.model,
        "embedding_dim": batch.dim,
    }


def _load(doc_id: str, chunk_id: str) -> dict:
    chunk = db.chunk_full(chunk_id)
    if not chunk or chunk["document_id"] != doc_id:
        raise ChunkEditError("切片不存在或不属于该文档")
    return chunk


def _doc_markdown(doc: dict) -> str:
    return doc.get("content_md") or ""


async def edit_chunk(doc_id: str, chunk_id: str, content: str, identity, doc: dict) -> dict:
    """改写切片正文：重新分词、重算向量，偏移保持不动以便原文仍能高亮。"""
    chunk = _load(doc_id, chunk_id)
    text = (content or "").strip()
    if len(text) < MIN_PART:
        raise ChunkEditError("切片内容太短，至少 4 个字")

    section = chunk.get("section") or ""
    db.update_chunk(
        chunk_id,
        {
            "content": text,
            "char_count": len(text),
            "tokens": _tokens(section, text),
            **(await _embed_fields(section, text)),
            "edited": 1,
            "locked": 0,  # 内容变了，原先的「人工已确认」不再成立
            "origin_content": chunk.get("origin_content") or chunk["content"],
            "edited_by": _operator(identity),
            "edited_at": db.now(),
        },
    )
    db.sync_chunk_fts(chunk_id)
    db.add_chunk_revision(doc_id, chunk_id, "edit", chunk["content"], text, _operator(identity))
    return db.chunk_full(chunk_id)


async def merge_prev(doc_id: str, chunk_id: str, identity, doc: dict) -> dict:
    """与上一片合并：内容上下拼接，保留上一片的起点与本片的终点。"""
    chunk = _load(doc_id, chunk_id)
    items = db.chunks_of(doc_id)
    index = next((i for i, item in enumerate(items) if item["id"] == chunk_id), -1)
    if index <= 0:
        raise ChunkEditError("这是第一片，没有可合并的上一片")

    prev = items[index - 1]
    merged = f"{prev['content'].rstrip()}\n{chunk['content'].lstrip()}".strip()
    section = chunk.get("section") or prev.get("section") or ""
    start = prev.get("start_offset") if prev.get("start_offset") is not None else chunk.get("start_offset")
    end = chunk.get("end_offset") if chunk.get("end_offset") is not None else prev.get("end_offset")

    db.update_chunk(
        prev["id"],
        {
            "content": merged,
            "char_count": len(merged),
            "section": section,
            "kind": chunk.get("kind") or prev.get("kind") or "",
            "start_offset": start,
            "end_offset": end,
            "tokens": _tokens(section, merged),
            **(await _embed_fields(section, merged)),
            "edited": 1,
            "locked": 0,
            "excluded": 0,  # 合并后的新片恢复参与检索

            "origin_content": prev.get("origin_content") or prev["content"],
            "edited_by": _operator(identity),
            "edited_at": db.now(),
        },
    )
    db.sync_chunk_fts(prev["id"])
    db.delete_chunk(chunk_id)
    db.renumber_chunks(doc_id)
    db.add_chunk_revision(
        doc_id,
        prev["id"],
        "merge",
        f"【第{prev['seq'] + 1}片】{prev['content']}\n\n【第{chunk['seq'] + 1}片】{chunk['content']}",
        merged,
        _operator(identity),
    )
    return db.chunk_full(prev["id"])


async def split_chunk(doc_id: str, chunk_id: str, offset: int, identity, doc: dict) -> dict:
    """按字符位置把一片拆成两片，两段各自重新定位回原文。"""
    chunk = _load(doc_id, chunk_id)
    content = chunk["content"]
    offset = int(offset)
    if offset <= 0 or offset >= len(content):
        raise ChunkEditError("拆分位置超出切片范围")

    first = content[:offset].rstrip()
    second = content[offset:].lstrip()
    if len(first) < MIN_PART or len(second) < MIN_PART:
        raise ChunkEditError("拆分后的两段都要至少 4 个字")

    markdown = _doc_markdown(doc)
    section = chunk.get("section") or ""
    cursor = chunk.get("start_offset") or 0
    first_span = locate_text(first, markdown, cursor) or (chunk.get("start_offset"), None)
    second_span = locate_text(second, markdown, (first_span[1] or cursor) + 1)

    db.update_chunk(
        chunk_id,
        {
            "content": first,
            "char_count": len(first),
            "start_offset": first_span[0],
            "end_offset": first_span[1],
            "tokens": _tokens(section, first),
            **(await _embed_fields(section, first)),
            "edited": 1,
            "locked": 0,
            "origin_content": chunk.get("origin_content") or chunk["content"],
            "edited_by": _operator(identity),
            "edited_at": db.now(),
        },
    )
    db.sync_chunk_fts(chunk_id)

    new_id = db.new_id("chunk")
    db.insert_chunk(
        {
            "id": new_id,
            "document_id": doc_id,
            "seq": chunk["seq"] + 1,
            "content": second,
            "section": section,
            "page_no": chunk.get("page_no"),
            "kind": chunk.get("kind") or "",
            "start_offset": second_span[0] if second_span else None,
            "end_offset": second_span[1] if second_span else None,
            "edited": 1,
            "origin_content": second,
            "edited_by": _operator(identity),
            "edited_at": db.now(),
            "tokens": _tokens(section, second),
            **(await _embed_fields(section, second)),
        }
    )
    db.renumber_chunks(doc_id)
    db.add_chunk_revision(doc_id, chunk_id, "split", content, f"{first}\n---\n{second}", _operator(identity))
    return db.chunk_full(new_id)


async def set_flags(
    doc_id: str,
    chunk_id: str,
    identity,
    locked: bool | None = None,
    excluded: bool | None = None,
) -> dict:
    """切换锁定/排除；排除时同步把该片从 FTS 里摘掉，恢复时再放回。"""
    chunk = _load(doc_id, chunk_id)
    fields: dict = {}
    actions: list[tuple[str, str]] = []
    if locked is not None:
        fields["locked"] = 1 if locked else 0
        actions.append(("lock" if locked else "unlock", "锁定" if locked else "解锁"))
    if excluded is not None:
        fields["excluded"] = 1 if excluded else 0
        actions.append(("exclude" if excluded else "restore", "排除检索" if excluded else "恢复检索"))
        fields["edited_by"] = _operator(identity)
        fields["edited_at"] = db.now()
    if not fields:
        raise ChunkEditError("没有需要修改的标记")

    db.update_chunk(chunk_id, fields)
    if excluded is not None:
        db.sync_chunk_fts(chunk_id)
    before = chunk["content"]
    for action, label in actions:
        db.add_chunk_revision(doc_id, chunk_id, action, before, label, _operator(identity))
    return db.chunk_full(chunk_id)
