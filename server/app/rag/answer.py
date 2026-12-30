"""生成答案：引用溯源、无答案拒答、离线抽取式兜底。

所有回答都必须能回到 chunk（文档 / 章节 / 页码 / 原文），
没有可靠依据时明确说「未找到」，不让模型硬编。
"""

from __future__ import annotations

import re
from typing import Any, AsyncIterator

from ..llm.client import get_llm
from .prompts import (
    NO_ANSWER_TEMPLATE,
    REFUSAL,
    RESTRICTED_HINT,
    RESTRICTED_REFUSAL,
    SYSTEM_PROMPT,
    build_context,
    build_user_prompt,
)
from .text import split_sentences, tokenize

CITE_RE = re.compile(r"\[(\d{1,2})\]")


def expand_query(question: str, history: list[dict[str, Any]]) -> str:
    """追问改写：短句且含指代时，把上一轮用户问题拼进来，提升召回。"""
    q = (question or "").strip()
    if len(q) > 14 or not history:
        return q
    last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    if not last_user:
        return q
    if any(k in q for k in ("那", "这个", "那个", "它", "呢", "还", "呢？")):
        return f"{last_user[:80]} {q}"
    return q


def _pick_quote(question: str, content: str, limit: int = 220) -> str:
    tokens = [t for t in tokenize(question) if len(t) > 1]
    sentences = split_sentences(content)
    if not sentences:
        return content[:limit]
    best = sentences[0]
    best_hits = -1
    for sentence in sentences:
        hits = sum(1 for t in tokens if t in sentence)
        if hits > best_hits:
            best, best_hits = sentence, hits
    quote = best.strip()
    if len(quote) > limit:
        quote = quote[:limit].rstrip() + "…"
    return quote


def _offline_answer(question: str, hits: list) -> str:
    """没有大模型时的抽取式回答：原文片段 + 编号引用，保证链路可用。"""
    lines: list[str] = []
    for i, hit in enumerate(hits[:2], start=1):
        if i > 1 and hit.rerank_score < hits[0].rerank_score * 0.7:
            break
        page = f"（第 {hit.page_no} 页）" if hit.page_no else ""
        section = f"·{hit.section}" if hit.section else ""
        quote = _pick_quote(question, hit.content)
        lead = "根据" if i == 1 else "另外，"
        lines.append(f"{lead}《{hit.doc_title}》{section}{page}的规定：{quote} [{i}]")
    if not lines:
        return NO_ANSWER_TEMPLATE
    lines.append("\n以上依据来自公司知识库，具体执行以最新生效版本为准。")
    return "\n\n".join(lines)


def _parse_citations(answer: str, hits: list, question: str) -> list[dict[str, Any]]:
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for raw in CITE_RE.findall(answer):
        idx = int(raw)
        if idx in seen or idx < 1 or idx > len(hits):
            continue
        seen.add(idx)
        hit = hits[idx - 1]
        out.append(
            {
                "index": idx,
                "chunk_id": hit.chunk_id,
                "document_id": hit.document_id,
                "doc_title": hit.doc_title,
                "section": hit.section,
                "page_no": hit.page_no,
                "version": hit.version,
                "effective_date": hit.effective_date,
                "security_level": hit.security_level,
                "quote": _pick_quote(question, hit.content),
                "score": hit.rerank_score,
                "rank": idx,
            }
        )
    return out


def _refused(answer: str) -> bool:
    text = (answer or "").strip()
    return REFUSAL in text and not CITE_RE.search(text)


async def stream_answer(
    *,
    question: str,
    hits: list,
    history: list[dict[str, Any]],
    temperature: float,
    blocked: int = 0,
    blocked_best: float = 0.0,
    threshold: float = 0.35,
) -> AsyncIterator[dict[str, Any]]:
    """产出 delta / end 事件；end 里带 answer_status、confidence、citations。"""
    top_score = hits[0].rerank_score if hits else 0.0
    # 「答案存在但无权看」：被 ACL 挡掉的候选相关性明显高于可见候选
    restricted = bool(hits) and blocked > 0 and blocked_best >= max(0.45, top_score * 1.25)
    weak = bool(hits) and top_score < float(threshold)

    if restricted or weak or not hits:
        if restricted:
            text = RESTRICTED_REFUSAL
        else:
            text = NO_ANSWER_TEMPLATE
            if blocked and blocked_best >= 0.45:
                text += RESTRICTED_HINT.format(count=blocked)
        for i in range(0, len(text), 16):
            yield {"type": "delta", "text": text[i : i + 16]}
        yield {
            "type": "end",
            "content": text,
            "answer_status": "no_answer",
            "confidence": top_score,
            "citations": [],
            "model": "guard",
            "reason": "restricted" if restricted else "low_confidence",
        }
        return

    llm = get_llm()
    if not llm:
        text = _offline_answer(question, hits)
        if _refused(text) and blocked:
            text += RESTRICTED_HINT.format(count=blocked)
        for i in range(0, len(text), 12):
            yield {"type": "delta", "text": text[i : i + 12]}
        status = "no_answer" if _refused(text) else "answered"
        yield {
            "type": "end",
            "content": text,
            "answer_status": status,
            "confidence": top_score,
            "citations": [] if status == "no_answer" else _parse_citations(text, hits, question),
            "model": "extractive-offline",
        }
        return

    context = build_context(hits)
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for m in history[-4:]:
        if m["role"] in {"user", "assistant"} and m["content"].strip():
            messages.append({"role": m["role"], "content": m["content"][:800]})
    messages.append({"role": "user", "content": build_user_prompt(question, context)})

    parts: list[str] = []
    async for event in llm.stream_chat(messages, temperature=float(temperature)):
        if event["type"] == "delta":
            parts.append(event["text"])
            yield {"type": "delta", "text": event["text"]}

    answer = "".join(parts).strip()
    if not answer:
        answer = NO_ANSWER_TEMPLATE
    status = "no_answer" if _refused(answer) else "answered"
    citations = [] if status == "no_answer" else _parse_citations(answer, hits, question)
    if status == "no_answer" and blocked:
        tail = RESTRICTED_HINT.format(count=blocked)
        answer += tail
        yield {"type": "delta", "text": tail}
    yield {
        "type": "end",
        "content": answer,
        "answer_status": status,
        "confidence": top_score,
        "citations": citations,
        "model": llm.model,
    }


async def answer_once(
    *,
    question: str,
    hits: list,
    history: list[dict[str, Any]] | None = None,
    temperature: float = 0.2,
    blocked: int = 0,
    blocked_best: float = 0.0,
    threshold: float = 0.35,
) -> dict[str, Any]:
    """评测用：把流式结果收成一次性结果。"""
    final: dict[str, Any] = {
        "content": "",
        "answer_status": "no_answer",
        "confidence": 0.0,
        "citations": [],
        "model": "",
    }
    async for event in stream_answer(
        question=question,
        hits=hits,
        history=history or [],
        temperature=temperature,
        blocked=blocked,
        blocked_best=blocked_best,
        threshold=threshold,
    ):
        if event["type"] == "end":
            final.update(event)
    return final
