"""答案事实校验：抓「看起来像真的、但引用里没有」的数字。

大模型最典型的幻觉不是整段瞎编，而是把条件改掉：制度写「满 12 个月」，
答成「满 6 个月」；制度写「5 天」，答成「10 天」。这类错误用要点匹配很难发现，
但数字型事实可以机械校验：答案里出现的「数字 + 单位」必须能在引用原文中找到。

策略偏保守：只要数字本身在引用文本里出现过就算通过，避免因为写法差异
（「12 个月」vs「十二个月」vs「12 个月以上」）误报。
"""

from __future__ import annotations

import re
import unicodedata

# 数字 + 单位：只校验有业务含义的量化事实，纯编号（[1]、第 2 条）不参与
_FACT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(个工作日|个自然日|工作日|自然日|个?月|天|年|周|小时|分钟|次|元|%|倍|人|岁)"
)

_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n: int) -> str:
    """1..99 的阿拉伯数字转中文，用来比对「十二个月」这种写法。"""
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    tens, ones = divmod(n, 10)
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")


def _squash(text: str) -> str:
    """去掉空白并统一全半角，避免「12 个月」和「12个月」对不上。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def extract_facts(answer: str) -> list[tuple[str, str]]:
    """抽出答案里的量化事实，返回 (数字, 单位) 列表，去重保序。"""
    out: list[tuple[str, str]] = []
    for num, unit in _FACT_RE.findall(_squash(answer)):
        # [1] 这类引用编号后面不跟单位，不会被匹配；这里再排掉「第 3 条」式编号
        if num in {"1", "2", "3"} and unit in {"年", "月"}:
            continue
        item = (num, unit)
        if item not in out:
            out.append(item)
    return out


def _has_number(corpus: str, num: str) -> bool:
    """数字必须独立出现，不能是「2026」里的「26」这种子串。"""
    return re.search(rf"(?<![\d.]){re.escape(num)}(?![\d.])", corpus) is not None


def unsupported_facts(answer: str, cited_texts: list[str]) -> list[dict[str, str]]:
    """返回在引用原文里找不到依据的量化事实。

    cited_texts 只传「答案真正引用到的切片」，传全部召回片段会把幻觉放过去：
    模型完全可以引用 [1]，却用 [3] 里的数字。
    """
    if not answer or not cited_texts:
        return []
    corpus = _squash("\n".join(cited_texts))
    missing: list[dict[str, str]] = []
    for num, unit in extract_facts(answer):
        if _has_number(corpus, num):
            continue
        try:
            cn = _cn_number(int(float(num)))
        except (TypeError, ValueError):
            cn = ""
        if cn and cn in corpus:
            continue
        missing.append({"value": f"{num}{unit}", "unit": unit})
    return missing
