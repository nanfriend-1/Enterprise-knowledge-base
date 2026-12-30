"""切片定位：把切片映射回 Markdown 原文的字符区间，供可视化高亮使用。

为什么不直接在切片阶段记偏移
----------------------------
切片器里一块正文可能被拆成多段、表格会被按行切开并重复表头，
记「块内偏移」需要把偏移一路透传，改动面很大且容易错位。
这里改成入库后的独立对齐步骤：不改切片算法，只补一份「切片 → 原文区间」的映射。

对齐策略
--------
1. 归一化：原文与切片都去掉排版符号（空白、#、|、*、`、>、-），
   这样标题「## 年假」、表格「| 年假 |」、列表「- 年假」在两边都能对上。
2. 行级锚点：用切片里第一行足够长的文本作为起点锚，从上一个切片的锚点之后开始找，
   保证切片与原文单调向前；表格被切开后重复的表头找不到也不影响，
   因为它后面的数据行会作为兜底锚点。
3. 终点：取切片里「最后一个能匹配上的行」的末尾，并补齐到行尾，
   避免高亮切在半个字或半行上。

人工拆分、编辑后的切片也用同一套逻辑重新定位，保证原文高亮和切片内容一致。
"""

from __future__ import annotations

from typing import Any

# 归一化时丢弃的排版符号；两边同时丢弃，所以不会造成内容错位
MARKUP = set("#|*`>-•·\u3000")
MIN_ANCHOR = 4      # 锚点行最短长度，太短容易匹配到无关位置
MAX_JUMP = 240      # 相邻两行在原文中的最大跳跃，超过视为没找到


def _keep(ch: str) -> bool:
    return ch not in MARKUP and not ch.isspace()


def _norm(text: str | None) -> str:
    return "".join(ch for ch in (text or "") if _keep(ch))


def _norm_with_index(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text or ""):
        if _keep(ch):
            chars.append(ch)
            index.append(i)
    return "".join(chars), index


def _extend_to_line_end(markdown: str, end: int) -> int:
    """把结束位置推到行尾，避免高亮停在句子中间。"""
    newline = markdown.find("\n", end)
    if newline == -1:
        return len(markdown)
    return newline


def _locate(
    content: str,
    norm_md: str,
    index: list[int],
    markdown: str,
    cursor: int,
) -> tuple[int, int, int] | None:
    """在归一化原文里定位一段内容，返回 (原文起点, 原文终点, 下一个游标)。"""
    lines = [n for n in (_norm(line) for line in (content or "").splitlines()) if n]
    if not lines or not norm_md:
        return None

    anchor_pos, anchor_len = -1, 0
    for line in lines:
        if len(line) < MIN_ANCHOR:
            continue
        pos = norm_md.find(line, cursor)
        if pos != -1:
            anchor_pos, anchor_len = pos, len(line)
            break
    if anchor_pos == -1:
        # 兜底：起点可能落在游标之前（重复段落、切片被合并），退回全文搜索
        for line in lines:
            if len(line) < MIN_ANCHOR:
                continue
            pos = norm_md.find(line)
            if pos != -1:
                anchor_pos, anchor_len = pos, len(line)
                break
    if anchor_pos == -1:
        return None

    end_pos = anchor_pos + anchor_len
    walk = anchor_pos
    for line in lines:
        if len(line) < MIN_ANCHOR:
            continue
        pos = norm_md.find(line, walk)
        if pos == -1 or pos - walk > MAX_JUMP:
            continue
        walk = pos + len(line)
        end_pos = max(end_pos, walk)

    end_pos = min(end_pos, len(index))
    if end_pos <= 0:
        return None
    start_offset = index[anchor_pos]
    end_offset = _extend_to_line_end(markdown, index[end_pos - 1] + 1)
    return start_offset, end_offset, anchor_pos + anchor_len


def locate_chunks(chunks: list[dict[str, Any]], markdown: str) -> int:
    """就地写入每个切片的 start_offset / end_offset，返回定位成功的数量。"""
    if not chunks:
        return 0
    norm_md, index = _norm_with_index(markdown or "")
    if not norm_md:
        for chunk in chunks:
            chunk["start_offset"] = chunk["end_offset"] = None
        return 0

    cursor = 0
    located = 0
    for chunk in chunks:
        found = _locate(chunk.get("content") or "", norm_md, index, markdown, cursor)
        if not found:
            chunk["start_offset"] = chunk["end_offset"] = None
            continue
        start, end, cursor = found
        chunk["start_offset"] = start
        chunk["end_offset"] = end
        located += 1
    return located


def locate_text(content: str, markdown: str, cursor: int = 0) -> tuple[int, int] | None:
    """定位单段内容（人工拆分/编辑后用），返回 (start, end) 或 None。"""
    norm_md, index = _norm_with_index(markdown or "")
    found = _locate(content, norm_md, index, markdown, cursor)
    return (found[0], found[1]) if found else None
