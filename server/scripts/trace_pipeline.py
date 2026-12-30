#!/usr/bin/env python
"""离线跑一遍切片流水，逐步打印每个阶段的产物（默认不落库、不改文档状态）。

用途：观察 process_document 内部各阶段的数据形态，排查切片质量问题。

用法：
    cd server
    ./.venv/bin/python scripts/trace_pipeline.py --doc doc_xxxx        # 用库里已上传的文档
    ./.venv/bin/python scripts/trace_pipeline.py --file ~/x.pdf -v     # 直接喂任意文件
    ./.venv/bin/python scripts/trace_pipeline.py --doc doc_xxxx --commit   # 走真实 process_document 并落库

阶段与 process_document 一一对应：
    locate → parse（文件 → blocks）→ chunk（blocks → chunks）→ embed（分批向量化）
--commit 才包含 store（写 chunks/chunks_fts）与 ready（状态流转）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.llm.embedding import embed_texts, info as embedding_info  # noqa: E402
from app.rag.chunk import chunk_blocks  # noqa: E402
from app.rag.ingest import _locate_file, process_document  # noqa: E402
from app.rag.parse import parse_file  # noqa: E402
from app.store import db  # noqa: E402


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _flat(text: str) -> str:
    return " ".join((text or "").split())


def _clip(text: str, width: int) -> str:
    flat = _flat(text)
    return flat[:width] + ("…" if len(flat) > width else "")


def _kind(block) -> str:
    if block.is_table:
        return "table"
    if block.is_heading:
        return "heading"
    return "para"


def _rule(title: str) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def _stage(name: str, ms: float, **fields) -> None:
    detail = "  ".join(f"{k}={v}" for k, v in fields.items())
    print(f"[stage] {name:<8} {ms:>8.2f}ms   {detail}")


def resolve_file(doc_id: str | None, file_arg: str | None) -> tuple[Path | None, dict]:
    if file_arg:
        path = Path(file_arg).expanduser()
        return (path if path.exists() else None), {}
    if not doc_id:
        raise SystemExit("需要 --doc 或 --file")
    doc = db.get_document(doc_id)
    if not doc:
        raise SystemExit(f"文档不存在：{doc_id}")
    return _locate_file(doc), doc


async def run(doc_id: str | None, file_arg: str | None, commit: bool, verbose: bool, embed: bool) -> None:
    path, doc = resolve_file(doc_id, file_arg)
    if not path:
        raise SystemExit("原始文件不存在，无法解析")

    _rule("0. 输入")
    print(f"doc_id      : {doc_id or '(未提供)'}")
    print(f"title       : {doc.get('title', '(未知)')}")
    print(f"status      : {doc.get('status', '-')}   acl_configured={doc.get('acl_configured', '-')}")
    print(f"file        : {path}")
    print(f"size        : {path.stat().st_size:,} bytes")
    print(f"embedding   : {embedding_info()}")

    if commit:
        if not doc_id:
            raise SystemExit("--commit 需要 --doc")
        _rule("commit：调用 process_document（会写库并改状态）")
        started = time.perf_counter()
        result = await process_document(doc_id)
        _stage("commit", _ms(started), status=result.get("status"), chunk_count=result.get("chunk_count"))
        print("已落库，日志见 server/data/logs/app.jsonl")
        return

    cfg = db.get_settings()
    print(f"chunk_size  : {cfg['chunk_size']}   chunk_overlap: {cfg['chunk_overlap']}")

    # ---- 1. parse：文件 → blocks
    _rule("1. parse：文件 → ParsedDocument.blocks")
    started = time.perf_counter()
    parsed = parse_file(path)
    parse_ms = _ms(started)
    headings = parsed.heading_count
    tables = parsed.table_count
    _stage(
        "parse", parse_ms,
        source_type=parsed.source_type,
        title=parsed.title,
        blocks=len(parsed.blocks),
        headings=headings,
        tables=tables,
        paragraphs=len(parsed.blocks) - headings - tables,
        chars=parsed.char_count,
    )
    print(f"\n{'#':>3}  {'kind':<8}{'page':>5}  {'chars':>6}  section / text")
    print("-" * 78)
    limit = len(parsed.blocks) if verbose else 12
    for i, block in enumerate(parsed.blocks[:limit]):
        section = _clip(" / ".join(block.section_path), 22)
        text = _clip(block.text, 44 if not verbose else 80)
        page = block.page_no or "-"
        print(f"{i:>3}  {_kind(block):<8}{str(page):>5}  {len(block.text):>6}  {section} | {text}")
    if len(parsed.blocks) > limit:
        print(f"... 共 {len(parsed.blocks)} 个 block，加 -v 看全部")

    # ---- 2. chunk：blocks → chunks
    _rule("2. chunk：blocks → chunks（chunk_blocks）")
    started = time.perf_counter()
    pieces = chunk_blocks(parsed.blocks, size=int(cfg["chunk_size"]), overlap=int(cfg["chunk_overlap"]))
    lengths = [len(p.content) for p in pieces] or [0]
    _stage(
        "chunk", _ms(started),
        chunks=len(pieces),
        min_chars=min(lengths),
        max_chars=max(lengths),
        avg_chars=round(sum(lengths) / len(lengths), 1),
        sections=len({p.section for p in pieces}),
    )
    print(f"\n{'seq':>3}  {'page':>4}  {'chars':>6}  section / text")
    print("-" * 78)
    for seq, piece in enumerate(pieces):
        section = _clip(piece.section, 20)
        text = _clip(piece.content, 120 if verbose else 42)
        page = piece.page_no or "-"
        print(f"{seq:>3}  {str(page):>4}  {len(piece.content):>6}  {section} | {text}")
    longest = max(pieces, key=lambda p: len(p.content)) if pieces else None
    if longest:
        print(f"\n最长块：seq={pieces.index(longest)} chars={len(longest.content)} section={_clip(longest.section, 30)}")
        print(f"  {_clip(longest.content, 240)}")

    # ---- 3. embed：分批向量化
    _rule("3. embed：chunks → 向量（批量 16 条）")
    if not embed:
        print("已跳过（--no-embed）。真实链路里这一步每批都会写一条 ingest.stage 日志。")
        return
    batch = 16
    total_ms = 0.0
    dim = 0
    for i in range(0, len(pieces), batch):
        part = pieces[i : i + batch]
        started = time.perf_counter()
        vectors = await embed_texts([f"{p.section}\n{p.content}" for p in part])
        cost = _ms(started)
        total_ms += cost
        dim = len(vectors[0]) if vectors else 0
        _stage("embed", cost, batch=i // batch + 1, items=len(part), dim=dim, ok=bool(vectors))
    print(f"\n合计 {total_ms:.2f}ms，维度 {dim}，provider={embedding_info().get('provider')}")


def main() -> None:
    parser = argparse.ArgumentParser(description="打印切片流水每一步的产物")
    parser.add_argument("--doc", help="数据库里的文档 id")
    parser.add_argument("--file", help="直接指定文件路径")
    parser.add_argument("--commit", action="store_true", help="走真实 process_document 并落库")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印全部 blocks / 更长的 chunk 预览")
    parser.add_argument("--no-embed", action="store_true", help="跳过向量化（更快）")
    args = parser.parse_args()
    asyncio.run(run(args.doc, args.file, args.commit, args.verbose, not args.no_embed))


if __name__ == "__main__":
    main()
