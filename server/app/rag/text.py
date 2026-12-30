"""文本处理：中文友好分词、句子切分、页眉页脚清理。"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
ASCII_RE = re.compile(r"[a-zA-Z0-9_.+#%-]+")

STOPWORDS = {
    "的", "了", "是", "在", "我", "有", "和", "就", "不", "人", "都", "一", "一个",
    "上", "也", "很", "到", "说", "要", "去", "会", "着", "没有", "看", "好", "自己",
    "这", "那", "吗", "呢", "啊", "吧", "怎么", "什么", "如何", "可以", "需要",
    "请问", "一下", "我们", "你们", "他们", "以及", "或者", "还是", "如果", "但是",
    "是否", "有没有", "能不能", "多少", "几天", "几号", "哪些", "哪个",
}

PAGE_NO_RE = re.compile(r"^\s*[-—_]?\s*(第?\s*\d+\s*页|page\s*\d+|\d+\s*/\s*\d+)\s*[-—_]?\s*$", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    """中文用字二元组，英文用单词，兼顾字面匹配与召回。"""
    text = (text or "").lower()
    tokens: list[str] = []
    tokens.extend(t for t in ASCII_RE.findall(text) if len(t) > 1)
    for seg in CJK_RE.findall(text):
        if len(seg) == 1:
            tokens.append(seg)
            continue
        tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return [t for t in tokens if t not in STOPWORDS]


def token_string(text: str) -> str:
    seen: list[str] = []
    for t in tokenize(text):
        if t not in seen:
            seen.append(t)
    return " ".join(seen[:400])


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?\n])", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def extract_numbers(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?", text or "")


def clean_text(text: str) -> str:
    text = (text or "").replace("\u3000", " ").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_page_noise(pages: list[tuple[int, str]], repeat_ratio: float = 0.6) -> list[tuple[int, str]]:
    """去掉 PDF 页眉页脚：跨页重复的短行、纯页码行。

    pages: [(page_no, text)]，返回清理后的同样结构。
    """
    if not pages:
        return []
    line_counts: Counter[str] = Counter()
    for _, text in pages:
        seen: set[str] = set()
        for line in text.splitlines():
            key = line.strip()
            if 2 <= len(key) <= 40 and key not in seen:
                seen.add(key)
                line_counts[key] += 1

    threshold = max(2, int(len(pages) * repeat_ratio))
    repeated = {line for line, n in line_counts.items() if n >= threshold}

    out: list[tuple[int, str]] = []
    for page_no, text in pages:
        kept: list[str] = []
        for line in text.splitlines():
            key = line.strip()
            if not key:
                kept.append("")
                continue
            if key in repeated or PAGE_NO_RE.match(key):
                continue
            kept.append(line)
        out.append((page_no, clean_text("\n".join(kept))))
    return out


def dedupe_paragraphs(blocks: Iterable[dict]) -> list[dict]:
    """相邻重复段落去重，避免 PDF 抽取重复文本进入切片。"""
    out: list[dict] = []
    last = ""
    for b in blocks:
        text = clean_text(b.get("text") or "")
        if not text or text == last:
            continue
        out.append({**b, "text": text})
        last = text
    return out
