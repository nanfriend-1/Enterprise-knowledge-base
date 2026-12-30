"""重排（rerank）：词法启发式 + 可选 LLM 打分。

混合检索解决「召得回」，重排解决「排得准」。制度规范类文档里编号、天数、
金额、章节标题非常关键，所以启发式重排会显式奖励：
- 问句实词覆盖（去掉「公司/员工/制度」这类泛词后）
- 数字命中（5 天 / 600 元 / 30 日）
- 章节标题命中
- 连续短语命中
LLM 模式会把候选片段交给模型打 0-10 分，失败自动回退启发式。
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..llm.client import get_llm
from .text import extract_numbers

# 这些词在制度类语料里几乎每篇都有，不能用来判断相关性
GENERIC = {
    "公司", "员工", "制度", "规定", "管理", "政策", "流程", "相关", "一般", "情况",
    "我们", "你们", "他们", "可以", "需要", "是否", "有没有", "提供", "一下", "时候",
    "问题", "咨询", "办理", "执行", "按照", "根据", "进行", "要求", "内容", "标准",
    "多少", "几天", "多久", "什么", "怎么", "怎样", "如何", "哪些", "哪个", "具体",
}

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-zA-Z][a-zA-Z0-9\-_.]{1,}")


def _segments(query: str) -> list[str]:
    """把问句切成「实词段」：先去掉泛词，再按中英文取连续片段。"""
    q = query
    for word in sorted(GENERIC, key=len, reverse=True):
        q = q.replace(word, "|")
    segs = [s.strip("的了呢吗呀是在和与及或") for s in _CJK_RUN.findall(q)]
    segs = [s for s in segs if len(s) >= 2]
    segs += [w.lower() for w in _ASCII_WORD.findall(q)]
    return segs


def _lcs_len(a: str, b: str) -> int:
    """最长公共子串长度（问句段一般不超过 15 字，直接暴力即可）。"""
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            if k > best:
                best = k
    return best


def _match_ratio(seg: str, text: str) -> float:
    if not seg:
        return 0.0
    return min(1.0, _lcs_len(seg, text) / len(seg))


def _phrase_hit(query: str, text: str) -> float:
    spans = [s for s in _CJK_RUN.findall(query) if len(s) >= 3]
    if not spans:
        return 0.0
    return max(min(1.0, _lcs_len(s, text) / len(s)) for s in spans)


def heuristic_score(query: str, item: Any) -> float:
    text = f"{item.doc_title}\n{item.section}\n{item.content}"
    segs = _segments(query)

    coverage = 0.0
    phrase = 0.0
    title_hit = 0.0
    if segs:
        total_w = 0.0
        got_w = 0.0
        for seg in segs:
            ratio = _match_ratio(seg, text)
            # 两字短段若完全没命中，多半是「有天」这类噪声，不参与扣分
            if ratio == 0 and len(seg) <= 2:
                continue
            weight = min(len(seg), 8)
            total_w += weight
            got_w += weight * ratio
            if ratio >= 0.999 and len(seg) >= 3:
                phrase = 1.0
            title_hit = max(title_hit, _match_ratio(seg, item.doc_title))
        coverage = got_w / total_w if total_w else 0.0

    numbers = extract_numbers(query)
    num_ratio = 0.0
    if numbers:
        num_ratio = sum(1 for n in numbers if n in text) / len(numbers)

    fusion = float(item.score or 0)
    if not segs and not numbers:
        return min(1.0, 0.55 * fusion + 0.45 * _phrase_hit(query, text))
    return min(
        1.0,
        0.52 * coverage + 0.14 * phrase + 0.12 * num_ratio + 0.07 * title_hit + 0.15 * fusion,
    )


async def rerank(query: str, items: list[Any], mode: str = "heuristic") -> None:
    if not items:
        return
    if mode == "off":
        for item in items:
            item.rerank_score = float(item.score or 0)
        return

    if mode == "llm":
        llm = get_llm()
        if llm and len(items) <= 12:
            brief = [
                {"id": i, "doc": item.doc_title, "section": item.section, "text": item.content[:260]}
                for i, item in enumerate(items, start=1)
            ]
            prompt = (
                "用户问题：\n"
                f"{query}\n\n候选片段：\n{json.dumps(brief, ensure_ascii=False)}\n\n"
                "请给每个片段打 0-10 分：能否直接回答这个问题。只输出 JSON 数组，"
                '形如 [{"id":1,"score":8}]。'
            )
            try:
                raw = await llm.complete(
                    [
                        {"role": "system", "content": "你只输出严格 JSON。"},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.0,
                )
                match = re.search(r"\[[\s\S]*\]", raw or "")
                data = json.loads(match.group()) if match else []
                by_id = {int(d["id"]): float(d["score"]) for d in data if isinstance(d, dict) and "id" in d}
                if by_id:
                    for i, item in enumerate(items, start=1):
                        score = max(0.0, min(10.0, by_id.get(i, 0.0))) / 10.0
                        item.rerank_score = 0.75 * score + 0.25 * float(item.score or 0)
                    return
            except Exception:
                pass

    for item in items:
        item.rerank_score = heuristic_score(query, item)
