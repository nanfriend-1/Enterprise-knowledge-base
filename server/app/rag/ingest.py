"""知识入库：上传草稿 → 解析切片 → 就绪 → 发布。

流程与 PRD 对齐：
- 管理员上传后只是草稿，不解析、不进检索
- 管理员保存文档阅读权限后，文档进入「待处理」
- 管理员点击「开启切片及后续流程」才解析、切片、向量化，产出「已就绪」
- 管理员确认发布后才进入检索；失败由超级管理员重试
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..config import KNOWLEDGE_DIR, UPLOAD_DIR
from ..llm.embedding import embed_batch, info as embedding_info
from ..obs.log import log_event, preview
from ..store import db
from .chunk import chunk_blocks
from .locate import locate_chunks
from .parse import ParsedDocument, parse_file, to_markdown
from .quality import assess as assess_quality
from .text import token_string

SOURCE_TYPE = {".md": "markdown", ".txt": "text", ".pdf": "pdf", ".docx": "docx"}

EMBED_BATCH = 16


def _resolve_collection(name: str, *, create_missing: bool = False) -> str:
    if not name or not name.strip():
        raise ValueError("请先选择集合；集合由超级管理员在「集合」页创建")
    record = db.collection_by_name(name)
    if record:
        return record["id"]
    if not create_missing:
        raise ValueError(f"集合「{name}」不存在；集合由超级管理员创建")
    return db.create_collection(name)["id"]


def _text_for_embedding(row: dict[str, Any]) -> str:
    """向量化文本 = 章节路径 + 正文，让条款标题也参与语义匹配。"""
    return f"{row.get('section') or ''}\n{row['content']}"


async def _build_chunks(
    parsed: ParsedDocument,
    cfg: dict[str, Any],
    *,
    doc_id: str = "",
    on_progress=None,
) -> list[dict[str, Any]]:
    pieces = chunk_blocks(parsed.blocks, size=int(cfg["chunk_size"]), overlap=int(cfg["chunk_overlap"]))
    rows: list[dict[str, Any]] = []
    for seq, piece in enumerate(pieces):
        content = piece.content
        # 章节完整路径参与关键词召回，「5. 规则 5.2 天数」能让条款标题被命中
        tokens = token_string(f"{piece.section} {content}")
        rows.append(
            {
                "id": db.new_id("chk"),
                "seq": seq,
                "content": content,
                "section": piece.section,
                "page_no": piece.page_no,
                "kind": piece.kind,
                "tokens": tokens,
                "embedding": None,
                "embedding_model": None,
                "embedding_dim": None,
            }
        )
    if on_progress:
        on_progress("chunk", "切片", len(rows), len(rows))

    total_batches = (len(rows) + EMBED_BATCH - 1) // EMBED_BATCH if rows else 0
    for i in range(0, len(rows), EMBED_BATCH):
        part = rows[i : i + EMBED_BATCH]
        started = time.perf_counter()
        batch = await embed_batch([_text_for_embedding(r) for r in part])
        for r, vec in zip(part, batch.vectors):
            r["embedding"] = json.dumps(vec)
            # 记下真实来源：ark 失败时会整批降级，这里如实写本地模型
            r["embedding_model"] = batch.model
            r["embedding_dim"] = batch.dim
        log_event(
            "ingest.stage",
            doc_id=doc_id,
            stage="embed",
            batch=i // EMBED_BATCH + 1,
            batches=total_batches,
            items=len(part),
            model=batch.model,
            dim=batch.dim,
            degraded=batch.degraded,
            ok=bool(batch),
            ms=round((time.perf_counter() - started) * 1000, 2),
        )
        if on_progress:
            on_progress("embed", "向量化", min(i + EMBED_BATCH, len(rows)), len(rows))
    return rows


def _locate_file(doc: dict[str, Any]) -> Path | None:
    candidates: list[Path] = []
    if doc.get("file_path"):
        candidates.append(Path(doc["file_path"]))
    name = doc.get("filename")
    if name:
        p = Path(name)
        candidates.extend([p] if p.is_absolute() else [UPLOAD_DIR / name, KNOWLEDGE_DIR / name])
    return next((p for p in candidates if p.exists()), None)


def _markdown_from_chunks(items: list[dict[str, Any]]) -> str:
    """切片拼接兜底：原文文件丢失时至少能看可读全文。"""
    parts: list[str] = []
    last_section = ""
    for chunk in items:
        section = (chunk.get("section") or "").strip()
        if section and section != last_section:
            parts.append(f"## {section}")
            last_section = section
        content = (chunk.get("content") or "").strip()
        if content:
            parts.append(content)
    return "\n\n".join(parts).strip()


def rebuild_source_markdown(doc_id: str) -> str:
    """按需重建并保存 Markdown 全文：优先重新解析原文件，其次用切片拼接。"""
    doc = db.get_document(doc_id)
    if not doc:
        return ""
    markdown = ""
    path = _locate_file(doc)
    if path:
        try:
            markdown = to_markdown(parse_file(path))
        except Exception:
            markdown = ""
    if not markdown:
        markdown = _markdown_from_chunks(db.chunks_of(doc_id))
    if markdown:
        db.update_document(doc_id, {"content_md": markdown})
    return markdown


def ensure_offsets(doc_id: str) -> None:
    """老数据自愈：切片还没记原文区间时，按当前 content_md 补一次定位。"""
    items = db.chunks_of(doc_id)
    if not items or all(item.get("start_offset") is not None for item in items):
        return
    doc = db.get_document(doc_id)
    markdown = (doc or {}).get("content_md") or ""
    if not markdown.strip():
        markdown = rebuild_source_markdown(doc_id)
    if not markdown.strip():
        return
    if locate_chunks(items, markdown):
        db.update_chunk_offsets(doc_id, items)


async def create_draft(
    path: Path,
    *,
    title: str,
    collection: str = "",
    version: str = "v1.0",
    effective_date: str = "",
    department: str = "全公司",
    security_level: str = "internal",
) -> dict[str, Any]:
    """只登记元数据，不切片；上传后是草稿。同时保存解析出的 Markdown 原文，供详情预览。"""
    doc_id = db.new_id("doc")
    content_md = None
    try:
        content_md = to_markdown(parse_file(path))
    except Exception:
        # 解析失败不阻塞上传，切片阶段再暴露具体错误
        content_md = None
    db.create_document(
        doc_id=doc_id,
        title=title,
        filename=path.name,
        source_type=SOURCE_TYPE.get(path.suffix.lower(), "text"),
        collection_id=_resolve_collection(collection),
        version=version,
        effective_date=effective_date,
        department=department,
        security_level=security_level,
        status="draft",
        file_path=str(path),
        content_md=content_md,
        acl_configured=0,
    )
    return db.get_document(doc_id) or {}


async def process_document(doc_id: str, on_progress=None) -> dict[str, Any]:
    """解析、切片、向量化；成功后置为「已就绪」，失败记录原因。

    每个阶段写一条 ingest.stage 日志，最后一条 ingest.done 汇总：
    locate → parse（文件 → blocks）→ chunk（blocks → chunks）→ embed（分批）→ store → ready
    同一套阶段通过 on_progress 推给前端任务进度条。
    """
    started = time.perf_counter()

    def report(stage: str, label: str, done: int = 0, total: int = 0) -> None:
        if on_progress:
            on_progress(stage, label, done, total)

    doc = db.get_document(doc_id)
    if not doc:
        raise ValueError("文档不存在")
    if not doc.get("acl_configured"):
        raise ValueError("请先由管理员设置文档阅读权限，再开启切片")

    log_event(
        "ingest.start",
        doc_id=doc_id,
        title=doc.get("title"),
        status=doc.get("status"),
        source_type=doc.get("source_type"),
        collection_id=doc.get("collection_id"),
        version=doc.get("version"),
        acl_configured=doc.get("acl_configured"),
        embedding=embedding_info(),
    )

    stage_at = time.perf_counter()
    report("locate", "读取原文件")
    path = _locate_file(doc)
    if not path:
        db.update_document(doc_id, {"status": "failed", "last_error": "原始文件不存在，无法解析"})
        log_event(
            "ingest.failed",
            level="error",
            doc_id=doc_id,
            stage="locate",
            error="原始文件不存在，无法解析",
            total_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        raise ValueError("原始文件不存在，无法解析")
    log_event(
        "ingest.stage",
        doc_id=doc_id,
        stage="locate",
        ms=round((time.perf_counter() - stage_at) * 1000, 2),
        file_path=str(path),
        size_bytes=path.stat().st_size,
    )

    db.update_document(doc_id, {"status": "processing", "last_error": None})
    try:
        # ---- 1. 解析：原文件 → ParsedDocument（blocks 列表）
        stage_at = time.perf_counter()
        report("parse", "解析文档结构")
        parsed = parse_file(path)
        headings = parsed.heading_count
        tables = parsed.table_count
        structure_ratio = round(headings / len(parsed.blocks), 3) if parsed.blocks else 0.0
        log_event(
            "ingest.stage",
            doc_id=doc_id,
            stage="parse",
            ms=round((time.perf_counter() - stage_at) * 1000, 2),
            source_type=parsed.source_type,
            parsed_title=parsed.title,
            blocks=len(parsed.blocks),
            headings=headings,
            tables=tables,
            paragraphs=len(parsed.blocks) - headings - tables,
            chars=parsed.char_count,
            structure_ratio=structure_ratio,
            sample=[
                {
                    "kind": b.kind,
                    "section": " / ".join(b.section_path),
                    "page_no": b.page_no,
                    "chars": len(b.text),
                    "evidence": b.evidence,
                    "text": preview(b.text, 60),
                }
                for b in parsed.blocks[:4]
            ],
        )
        # 质量闸门①：结构识别率过低 → 明确告知检索质量会退化，而不是假装正常
        if len(parsed.blocks) > 20 and structure_ratio < 0.05:
            log_event(
                "ingest.warning",
                level="warning",
                doc_id=doc_id,
                stage="parse",
                reason="no_structure",
                message="未识别到章节结构，引用将只能定位到页码",
                blocks=len(parsed.blocks),
                headings=headings,
            )

        # ---- 2. 切片：blocks → chunks（chunk_blocks）+ 分词 + 向量化
        cfg = db.get_settings()
        stage_at = time.perf_counter()
        rows = await _build_chunks(parsed, cfg, doc_id=doc_id, on_progress=on_progress)
        # 质量闸门②：切片为空直接判失败，不写「已就绪」让人以为能用
        if not rows:
            raise ValueError("切片结果为空：文档没有可切分的有效段落，请检查原文")

        size_limit = int(cfg["chunk_size"])
        lengths = [len(r["content"]) for r in rows]
        longest = max(rows, key=lambda r: len(r["content"]))
        saturated = sum(1 for n in lengths if n > size_limit * 0.9) / len(lengths)
        log_event(
            "ingest.stage",
            doc_id=doc_id,
            stage="chunk",
            ms=round((time.perf_counter() - stage_at) * 1000, 2),
            chunk_size=int(cfg["chunk_size"]),
            chunk_overlap=int(cfg["chunk_overlap"]),
            chunks=len(rows),
            min_chars=min(lengths),
            max_chars=max(lengths),
            avg_chars=round(sum(lengths) / len(lengths), 1),
            sections=len({r["section"] for r in rows}),
            saturated=round(saturated, 3),
            pages=len({r["page_no"] for r in rows if r["page_no"]}),
            sample=[
                {
                    "seq": r["seq"],
                    "section": r["section"],
                    "page_no": r["page_no"],
                    "chars": len(r["content"]),
                    "text": preview(r["content"], 60),
                }
                for r in rows[:3]
            ],
            longest={
                "seq": longest.get("seq"),
                "section": longest.get("section"),
                "chars": len(longest.get("content") or ""),
                "text": preview(longest.get("content"), 60),
            }
            if longest
            else None,
        )
        # 质量闸门③：块长几乎全部顶到窗口上限 → 结构没起作用，已退化为定长切
        if saturated > 0.8 and len(rows) > 3:
            log_event(
                "ingest.warning",
                level="warning",
                doc_id=doc_id,
                stage="chunk",
                reason="degenerated",
                message="多数块接近窗口上限，结构信号未生效，已退化为定长切片",
                chunks=len(rows),
                saturated=round(saturated, 3),
            )

        # ---- 3. 定位 + 入库：切片映射回原文区间 → chunks + FTS 索引
        stage_at = time.perf_counter()
        report("store", "定位原文并入库")
        markdown = to_markdown(parsed)
        located = locate_chunks(rows, markdown)
        db.replace_chunks(doc_id, rows)
        log_event(
            "ingest.stage",
            doc_id=doc_id,
            stage="store",
            ms=round((time.perf_counter() - stage_at) * 1000, 2),
            chunks_written=len(rows),
            fts_rows=len(rows),
            located=located,
            unlocated=len(rows) - located,
        )

        # ---- 4. 就绪：状态流转 + 原文刷新 + 入库质检
        stage_at = time.perf_counter()
        # 重新切片（元数据变更、重跑）不能把已发布的文档悄悄下架
        finish_status = "published" if doc.get("status") == "published" else "ready"
        quality = assess_quality(
            doc=doc,
            markdown=markdown,
            blocks=len(parsed.blocks),
            headings=headings,
            tables=tables,
            chunks=rows,
            siblings=db.document_versions(doc["title"]),
        )
        db.update_document(
            doc_id,
            {
                "status": finish_status,
                "content_md": markdown,
                "quality": json.dumps(quality, ensure_ascii=False),
            },
        )
        log_event(
            "ingest.stage",
            doc_id=doc_id,
            stage="ready",
            ms=round((time.perf_counter() - stage_at) * 1000, 2),
            content_md_chars=len(markdown),
            quality_score=quality["score"],
            quality_issues=len(quality["issues"]),
        )
        log_event(
            "ingest.done",
            doc_id=doc_id,
            status=finish_status,
            chunks=len(rows),
            total_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        report("ready", "处理完成")
    except Exception as exc:
        db.update_document(doc_id, {"status": "failed", "last_error": str(exc)[:500]})
        log_event(
            "ingest.failed",
            level="error",
            doc_id=doc_id,
            error=str(exc)[:500],
            total_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        raise
    return db.get_document(doc_id) or {}


def publish_document(doc_id: str) -> dict[str, Any]:
    """发布前校验权限已配置；已下架文档可直接重新上架。"""
    doc = db.get_document(doc_id)
    if not doc:
        raise ValueError("文档不存在")
    if doc["status"] not in {"ready", "archived"}:
        raise ValueError("只有「已就绪」或「已下架」的文档可以发布/上架")
    if doc["status"] == "archived" and not db.chunks_of(doc_id):
        raise ValueError("该文档没有可用切片，请重新开启切片后再上架")
    if not doc.get("acl_configured"):
        raise ValueError("请先设置文档阅读权限，再发布")
    for other in db.document_versions(doc["title"]):
        if other["id"] != doc_id and other.get("status") == "published":
            db.set_superseded(other["id"], doc_id)
    db.update_document(doc_id, {"status": "published"})
    return db.get_document(doc_id) or {}


async def reindex_embeddings(doc_ids: list[str] | None = None, on_progress=None) -> dict[str, Any]:
    """只重算向量：切片、原文区间、人工修正全部保留。

    这是「换向量模型」的最小动作；写入时顺带记录实际模型与维度，
    方便之后判断库内向量是否同源。
    """
    chunks = db.all_chunks_for_embedding(doc_ids)
    if not chunks:
        return {"chunks": 0, "model": None, "dim": None, "degraded_batches": 0}

    total = len(chunks)
    updated = 0
    degraded = 0
    model = None
    dim = None
    for i in range(0, total, EMBED_BATCH):
        part = chunks[i : i + EMBED_BATCH]
        batch = await embed_batch([_text_for_embedding(c) for c in part])
        model, dim = batch.model, batch.dim
        if batch.degraded:
            degraded += 1
        for c, vec in zip(part, batch.vectors):
            db.execute(
                "UPDATE chunks SET embedding=?, embedding_model=?, embedding_dim=? WHERE id=?",
                (json.dumps(vec), batch.model, batch.dim, c["id"]),
            )
            updated += 1
        if on_progress:
            on_progress("embed", "重算向量", min(i + EMBED_BATCH, total), total)
    return {
        "chunks": updated,
        "model": model,
        "dim": dim,
        "degraded_batches": degraded,
        "docs": len({c["document_id"] for c in chunks}),
    }


def _rebuild_candidates() -> list[dict[str, Any]]:
    """可重切的文档：有原始文件、非旧版本；草稿/待处理/就绪/已发布/已下架都算。"""
    return [
        d
        for d in db.list_documents()
        if d.get("file_path") and d.get("status") != "superseded"
    ]


def rebuild_preview() -> dict[str, Any]:
    """重切前先给用户看清单：谁会重切、谁因为人工修正被跳过。"""
    eligible = _rebuild_candidates()
    protected_ids = {d["id"] for d in db.docs_with_manual_edits()}
    protected = [
        {"id": d["id"], "title": d["title"], "status": d["status"]}
        for d in eligible
        if d["id"] in protected_ids
    ]
    untouchable = [d for d in eligible if not _locate_file(d)]
    return {
        "rebuildable": len(eligible) - len(protected) - len(untouchable),
        "protected": protected,
        "missing_file": [{"id": d["id"], "title": d["title"]} for d in untouchable],
    }


async def rebuild_all_chunks(protect_manual: bool = True, on_progress=None) -> dict[str, Any]:
    """按当前切片参数重切；默认跳过含人工修正的文档，不悄悄覆盖别人的修正。

    - protect_manual=True：有改写/锁定/排除/修订记录的文档整体跳过，返回在 skipped 里
    - protect_manual=False：全量重切，人工结果会被覆盖（调用方需二次确认）
    文档状态保持不变，已发布的不会被顺手下架。
    """
    docs = _rebuild_candidates()
    protected_ids = {d["id"] for d in db.docs_with_manual_edits()} if protect_manual else set()

    rebuilt: list[str] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    total = len(docs)
    cfg = db.get_settings()

    for index, doc in enumerate(docs, start=1):
        if doc["id"] in protected_ids:
            skipped.append({"id": doc["id"], "title": doc["title"], "reason": "含人工修正"})
            if on_progress:
                on_progress("rebuild", "重新切片", index, total)
            continue
        path = _locate_file(doc)
        if not path:
            skipped.append({"id": doc["id"], "title": doc["title"], "reason": "原始文件缺失"})
            if on_progress:
                on_progress("rebuild", "重新切片", index, total)
            continue
        if on_progress:
            on_progress("rebuild", f"重新切片：{doc['title'][:14]}", index - 1, total)
        try:
            parsed = parse_file(path)
            rows = await _build_chunks(parsed, cfg, doc_id=doc["id"])
            if not rows:
                raise ValueError("切片结果为空")
            markdown = to_markdown(parsed)
            locate_chunks(rows, markdown)
            db.replace_chunks(doc["id"], rows)
            db.update_document(doc["id"], {"content_md": markdown})
            rebuilt.append(doc["id"])
        except Exception as exc:  # 单篇失败不拖垮整批
            failed.append({"id": doc["id"], "title": doc["title"], "error": str(exc)[:200]})
        if on_progress:
            on_progress("rebuild", "重新切片", index, total)

    return {
        "rebuilt": len(rebuilt),
        "skipped": skipped,
        "failed": failed,
        "protected": protect_manual,
    }
