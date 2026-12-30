"""入库质检：把「这份文档检索出来靠不靠谱」变成可展示的结论。

公司知识库里真正拉低问答质量的往往不是模型，而是脏文档：扫描件 OCR 乱码、
没有章节结构、同名多份、没有生效日期、切片碎成一句一句。
这里在入库完成时算一份质检结果，存进 documents.quality，文档详情直接可见。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

# 允许出现的字符：中日韩、拉丁、数字、常用中英文标点与全角符号
_OK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbfa-zA-Z0-9\s，。、；：？！“”‘’（）《》【】…—·,.;:?!()\[\]<>%/\-+*=#@&$~_\n\r\t|]")

_ISSUE_WEIGHT = {"error": 15, "warning": 8, "info": 3}


def garbled_ratio(markdown: str) -> float:
    """乱码比例：不在正常文字/标点集合里的字符占比。"""
    text = markdown or ""
    if not text:
        return 0.0
    bad = 0
    for ch in text:
        if unicodedata.category(ch) in {"Cf", "Co", "Cs"} or ch == "\ufffd":
            bad += 1
        elif not _OK_RE.match(ch):
            bad += 1
    return bad / len(text)


def assess(
    *,
    doc: dict[str, Any],
    markdown: str,
    blocks: int,
    headings: int,
    tables: int,
    chunks: list[dict[str, Any]],
    siblings: list[dict[str, Any]],
) -> dict[str, Any]:
    """返回 {score, issues, chars, chunks, checked_at}，供文档详情展示。"""
    issues: list[dict[str, Any]] = []
    text = markdown or ""
    chars = len(text)

    if chars < 200:
        issues.append(
            {"code": "too_short", "level": "error", "message": "有效正文不足 200 字：可能是扫描件没 OCR 出来，或上传了空文件。"}
        )

    ratio = garbled_ratio(text)
    if ratio > 0.15:
        issues.append(
            {
                "code": "garbled",
                "level": "error",
                "message": f"乱码/异常字符占比 {ratio * 100:.0f}%：建议重新上传可复制文本，或先做 OCR 校对。",
            }
        )
    elif ratio > 0.05:
        issues.append(
            {
                "code": "garbled",
                "level": "warning",
                "message": f"异常字符占比 {ratio * 100:.0f}%：检索可能命中残缺片段，建议核对原文。",
            }
        )

    if blocks > 20 and headings == 0:
        issues.append(
            {
                "code": "no_structure",
                "level": "warning",
                "message": "没有识别到任何章节标题：引用只能定位到页码，答案也不好限定「哪一条」。",
            }
        )

    if not (doc.get("effective_date") or "").strip():
        issues.append(
            {"code": "no_effective_date", "level": "warning", "message": "没有填生效日期：新旧制度冲突时无法判断该用哪份。"}
        )

    published_same_title = [
        d for d in siblings if d.get("id") != doc.get("id") and d.get("status") == "published"
    ]
    if published_same_title:
        issues.append(
            {
                "code": "duplicate_title",
                "level": "warning",
                "message": f"库里已有 {len(published_same_title)} 份同名已发布文档：同名文档并存会让召回结果不稳定。",
            }
        )

    if chunks:
        tiny = sum(1 for c in chunks if len(c.get("content") or "") < 30)
        tiny_ratio = tiny / len(chunks)
        if tiny_ratio > 0.3:
            issues.append(
                {
                    "code": "tiny_chunks",
                    "level": "warning",
                    "message": f"{tiny_ratio * 100:.0f}% 的切片不足 30 字：条款容易被切碎，回答会丢条件。",
                }
            )
        if tables and "|" not in text:
            issues.append(
                {"code": "table_broken", "level": "info", "message": "识别到表格但没还原成表格结构：表内数值可能被拆成乱序文本。"}
            )

    score = 100
    for issue in issues:
        score -= _ISSUE_WEIGHT.get(issue["level"], 5)
    return {
        "score": max(0, score),
        "issues": issues,
        "chars": chars,
        "chunks": len(chunks),
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
