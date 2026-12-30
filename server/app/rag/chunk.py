"""切片层：Block 序列 → Chunk 序列。与文件格式完全无关。

三条策略
--------
1. 章节栈：由 heading 的 level 驱动 push/pop，Chunk.section 存完整路径
   （"5. 带薪年休假规则 / 5.2 年假天数"），引用才能落到具体条款。
2. 表格保护：整表放得下就整块；放不下按行切、每片重复表头，
   行列永远对得上，不会出现「半张表」。
3. 句子级 overlap：只在完整句子边界重叠；取不到完整句子就不重叠，
   宁可少一点上下文也不切断句子。
   末尾再把 < min_chars 的碎片并入同章节邻块，消除「员工反馈可分为：」这类噪声块。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .parse import HEADING, LIST, PARA, TABLE, Block
from .text import clean_text, split_sentences

DEFAULT_MIN_CHARS = 40


@dataclass(slots=True)
class Chunk:
    content: str
    section: str = ""
    section_path: tuple[str, ...] = ()
    page_no: int | None = None
    kind: str = PARA


def _split_paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n{1,}", text or "") if p.strip()]


def _tail_overlap(text: str, overlap: int) -> str:
    """取末尾若干完整句子作为下一块的开头。凑不出完整句子就返回空。"""
    if overlap <= 0:
        return ""
    tail = ""
    for sentence in reversed(split_sentences(text)):
        if len(tail) + len(sentence) > overlap:
            break
        tail = sentence + tail
    return tail


def split_table(markdown: str, size: int) -> list[str]:
    """把超长 Markdown 表格按行切开，每片都带表头。"""
    if len(markdown) <= size:
        return [markdown]
    lines = [line for line in markdown.splitlines() if line.strip()]
    if len(lines) < 3:
        return [markdown]

    header, body = lines[:2], lines[2:]
    budget = max(60, size - sum(len(h) + 1 for h in header))
    out: list[str] = []
    current: list[str] = []
    used = 0

    for row in body:
        if current and used + len(row) + 1 > budget:
            out.append("\n".join(header + current))
            current, used = [], 0
        current.append(row)
        used += len(row) + 1
    if current:
        out.append("\n".join(header + current))
    return out or [markdown]


def _merge_fragments(chunks: list[Chunk], size: int, min_chars: int) -> list[Chunk]:
    """碎片合并：过短的正文块并入同章节的相邻块。表格不参与合并。"""
    out: list[Chunk] = []
    for chunk in chunks:
        prev = out[-1] if out else None
        can_merge = (
            prev is not None
            and chunk.kind == PARA
            and prev.kind == PARA
            and chunk.section_path == prev.section_path
            and (len(chunk.content) < min_chars or len(prev.content) < min_chars)
            and len(prev.content) + len(chunk.content) + 1 <= int(size * 1.2)
        )
        if can_merge and prev is not None:
            out[-1] = Chunk(
                content=f"{prev.content}\n{chunk.content}",
                section=prev.section,
                section_path=prev.section_path,
                page_no=prev.page_no,
                kind=PARA,
            )
            continue
        out.append(chunk)
    return [c for c in out if len(c.content.strip()) >= 8]


def chunk_blocks(
    blocks: list[Block],
    *,
    size: int = 480,
    overlap: int = 80,
    min_chars: int = DEFAULT_MIN_CHARS,
) -> list[Chunk]:
    size = max(200, int(size))
    overlap = max(0, min(int(overlap), size // 2))

    chunks: list[Chunk] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    buf_page: int | None = None

    # 唯一的 h1 通常是文档标题，不进引用路径；多 h1 说明是并列章节，必须保留
    single_h1 = sum(1 for b in blocks if b.kind == HEADING and (b.level or 1) == 1) == 1

    def path() -> tuple[str, ...]:
        return tuple(text for level, text in stack if level > 1 or not single_h1)

    def section_text() -> str:
        return " / ".join(path())

    def emit(text: str, page_no: int | None, kind: str = PARA) -> None:
        cleaned = clean_text(text)
        if cleaned:
            chunks.append(
                Chunk(
                    content=cleaned,
                    section=section_text(),
                    section_path=path(),
                    page_no=page_no,
                    kind=kind,
                )
            )

    def flush() -> None:
        nonlocal buf, buf_page
        if buf:
            emit("\n".join(buf), buf_page)
        buf = []
        buf_page = None

    def push_long(piece: str, page_no: int | None) -> None:
        """单段超过窗口：按句子滑动窗口切。"""
        window = ""
        for sentence in split_sentences(piece):
            if len(window) + len(sentence) <= size:
                window += sentence
                continue
            if window:
                emit(window, page_no)
                window = _tail_overlap(window, overlap)
            else:
                step = max(1, size - overlap)
                for i in range(0, len(sentence), step):
                    part = sentence[i : i + size]
                    if part.strip():
                        emit(part, page_no)
                window = ""
        if window.strip():
            emit(window, page_no)

    def push(piece: str, page_no: int | None) -> None:
        nonlocal buf, buf_page
        piece = (piece or "").strip()
        if not piece:
            return

        if not buf:
            buf_page = page_no

        if len(buf) + len(piece) + 1 <= size:
            buf.append(piece)
            return

        flush()
        if len(piece) > size:
            push_long(piece, page_no)
            return

        carry = ""
        if chunks and overlap and chunks[-1].section_path == path() and chunks[-1].kind == PARA:
            carry = _tail_overlap(chunks[-1].content, overlap)
        buf = [carry, piece] if carry else [piece]
        buf_page = page_no

    for block in blocks:
        if block.kind == HEADING:
            flush()
            level = block.level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, block.text.strip()))
            continue

        if block.kind == TABLE:
            flush()
            for part in split_table(block.text, size):
                emit(part, block.page_no, kind=TABLE)
            continue

        # PARA / LIST：同一块内换行即段落边界
        for para in _split_paragraphs(block.text):
            push(para, block.page_no)

    flush()
    return _merge_fragments(chunks, size, min_chars)
