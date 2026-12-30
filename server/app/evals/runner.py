"""评测：文档召回率@k、综合命中率、MRR、引用准确率、无答案率、答案要点覆盖率。

「命中」分两级判定，避免把「内容明明能回答问题」误判成未命中：

1. 文档命中（doc）：召回切片所属文档标题与「期望文档」匹配。
   比较前先归一化：全角转半角、小写、去掉空格/标点、去掉 .md/.pdf 等扩展名，
   并允许包含关系，因此标题少写「（2026版）」、多了书名号都不会判错。
2. 内容命中（content）：文档标题没对上（文档改名、重建切片、期望文档填错），
   但召回切片本身已经覆盖答案要点（未配要点时退化为问题关键词覆盖率），
   说明这条切片确实能回答问题。

回答（answered）只看生成阶段是否给出答案、没有拒答；答案对不对由要点覆盖率
（answer_acc）衡量。命中管「找没找到依据」，回答管「有没有答出来」。

除打分外，这里还产出两样「能驱动下一步动作」的东西：
- suggestions：每个失败原因对应的优化动作和责任人（见 suggest.py）
- data_issues：失败是不是文档本身的问题（不存在 / 只有草稿 / 同名多版本）
以及事实校验 verify：答案里的数字型事实能不能在引用原文中找到。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from ..rag.answer import answer_once
from ..rag.search import Retrieved, search
from ..rag.text import tokenize
from ..rag.verify import unsupported_facts
from ..store import db
from .keys import norm_title as _key
from .suggest import collect_data_issues, primary_owner, suggest_for

_PAGE_MARK = re.compile(r"\s+")

# 内容命中阈值：要点至少覆盖一半（且至少 1 条）；无要点时要求问题关键词覆盖 60%
_POINT_RATIO = 0.5
_TERM_RATIO = 0.6

# 这几类用例的期望行为是「拒答」，不考核命中，只考核有没有守住边界
_REFUSE_CATEGORIES = {"permission", "no_answer", "hallucination"}


def _norm(text: str) -> str:
    return _PAGE_MARK.sub("", (text or "").lower())



def _identity(role: str) -> dict[str, Any]:
    record = db.user_by_role(role) or {}
    return {
        "role": role,
        "user_id": record.get("id"),
        "employee_id": record.get("employee_id"),
        "department": record.get("department"),
    }


def _coverage(answer: str, points: list[str]) -> float:
    if not points:
        return 0.0
    text = _norm(answer)
    hits = sum(1 for p in points if _norm(p) in text)
    return hits / len(points)


def _title_matches(title: str, expected: list[str]) -> bool:
    """标题是否命中期望文档（归一化后双向包含）。"""
    key = _key(title)
    if not key:
        return False
    for exp in expected or []:
        ek = _key(exp)
        if ek and (ek in key or (len(key) >= 4 and key in ek)):
            return True
    return False


def _doc_match(hits: list[Retrieved], expected: list[str]) -> tuple[int, Retrieved | None]:
    """返回（首次命中的排名，命中的切片）；0 表示没命中期望文档。"""
    keys = [k for k in (_key(e) for e in (expected or [])) if k]
    if not keys:
        return 0, None
    for rank, hit in enumerate(hits, start=1):
        title = _key(hit.doc_title)
        if not title:
            continue
        for key in keys:
            if key in title or (len(title) >= 4 and title in key):
                return rank, hit
    return 0, None


def _content_match(
    hits: list[Retrieved], points: list[str], question: str
) -> dict[str, Any] | None:
    """文档名没对上时，看召回切片内容能不能支撑这个问题。"""
    point_keys = [(p, _key(p)) for p in (points or [])]
    point_keys = [(p, k) for p, k in point_keys if k]
    terms = list(dict.fromkeys(tokenize(question or "")))

    best: dict[str, Any] | None = None
    for rank, hit in enumerate(hits, start=1):
        text = _key(hit.content)
        if not text:
            continue
        detail: dict[str, Any] = {
            "rank": rank,
            "chunk_id": hit.chunk_id,
            "document_id": hit.document_id,
            "doc_title": hit.doc_title,
            "section": hit.section,
            "score": round(hit.final_score or hit.rerank_score, 4),
        }
        if point_keys:
            covered = [p for p, k in point_keys if k in text]
            ratio = len(covered) / len(point_keys)
            if not covered or ratio < _POINT_RATIO:
                continue
            detail.update({"by": "points", "covered": covered, "coverage": round(ratio, 3)})
        else:
            matched = [t for t in terms if t in text]
            ratio = len(matched) / len(terms) if terms else 0.0
            if not terms or ratio < _TERM_RATIO:
                continue
            detail.update({"by": "terms", "covered": matched[:10], "coverage": round(ratio, 3)})
        if best is None or detail["coverage"] > best["coverage"]:
            best = detail
    return best


def _retrieval_snapshot(hits: list[Retrieved], expected: list[str]) -> list[dict[str, Any]]:
    """把这次召回的前 N 位固化下来，便于复盘「为什么是这个排名」。"""
    out: list[dict[str, Any]] = []
    for rank, hit in enumerate(hits, start=1):
        out.append(
            {
                "rank": rank,
                "chunk_id": hit.chunk_id,
                "document_id": hit.document_id,
                "doc_title": hit.doc_title,
                "section": hit.section,
                "page_no": hit.page_no,
                "score": round(hit.final_score or hit.rerank_score, 4),
                "matched": _title_matches(hit.doc_title, expected),
                "snippet": hit.content[:120].replace("\n", " "),
            }
        )
    return out


def _failure_reasons(
    result: dict[str, Any], expected: list[str], points: list[str], answerable: bool
) -> list[str]:
    """把「哪里出了问题」拆到可行动的分类，方便决定改文档、改切片还是改检索。"""
    if answerable and not result.get("configured"):
        return ["unset"]

    reasons: list[str] = []
    answered = bool(result["answered"])
    if answerable and not result["hit"]:
        reasons.append("unrecalled")
    if answerable and not answered:
        reasons.append("refused")
    if not answerable and answered:
        reasons.append("permission_leak" if result["category"] == "permission" else "over_answer")
    if answered:
        if not result["cited_docs"]:
            reasons.append("no_citation")
        elif expected and result["citation_ok"] < 0.999:
            reasons.append("bad_citation")
        if points and result["answer_acc"] < 0.999:
            reasons.append("missing_points")
        # 数字型事实在引用原文里找不到 → 典型的「条件被改写」幻觉，
        # 要点可能仍然覆盖，所以必须单独判一次。
        if (result.get("verify") or {}).get("unsupported"):
            reasons.append("unsupported_claim")
    return reasons


async def _eval_case(
    case: dict[str, Any],
    top_k: int,
    mode: str,
    with_answer: bool,
    sem: asyncio.Semaphore,
    documents: list[dict[str, Any]],
) -> dict[str, Any]:
    async with sem:
        # 评测由超级管理员发起，但内容检索使用普通员工身份，避免平台角色自动获得机密内容；
        # 越权用例仍以普通员工身份跑，验证「检索前过滤」。
        category = case["category"]
        role = "employee" if category == "permission" else "admin"
        user = _identity(role)
        started = time.time()
        outcome = await search(case["question"], user=user, top_k=top_k, mode=mode)
        hits = outcome.results[: max(4, top_k)]
        retrieved_docs = list(dict.fromkeys([h.doc_title for h in hits]))
        expected = case["expected_docs"]
        points = case.get("expected_points") or []

        # 无答案 / 越权 / 幻觉负样本的期望行为都是「拒答」，命中永远记 —
        answerable = category not in _REFUSE_CATEGORIES
        configured = bool(expected) or bool(points)
        doc_rank, doc_hit_obj = _doc_match(hits, expected) if answerable else (0, None)
        evidence = _content_match(hits, points, case["question"]) if answerable else None
        doc_hit = 1 if doc_rank else 0

        if not answerable:
            hit_kind, hit = "na", 0
        elif not configured:
            # 用例没填期望文档也没填答案要点，客观无法判分；记「待配置」而不是「未命中」
            hit_kind, hit = "unset", 0
        elif doc_hit:
            hit_kind, hit = "doc", 1
        else:
            hit_kind, hit = ("content", 1) if evidence else ("none", 0)
        rank = doc_rank or (evidence["rank"] if evidence else 0)
        mrr = 1.0 / rank if rank else 0.0

        result = {
            "case_id": case["id"],
            "question": case["question"],
            "category": category,
            "expected_docs": expected,
            "retrieved_docs": retrieved_docs,
            "cited_docs": [],
            "hit": hit,
            "hit_kind": hit_kind,
            "configured": 1 if configured else 0,
            "hit_detail": {
                "kind": hit_kind,
                "doc_rank": doc_rank,
                "doc_title": (doc_hit_obj.doc_title if doc_hit_obj else None),
                "rank": rank,
                "evidence": evidence,
            },
            "doc_hit": doc_hit,
            "mrr": mrr,
            "retrieval": _retrieval_snapshot(hits, expected),
            "failure_reasons": [],
            "citation_ok": 0.0,
            "answered": 0,
            "no_answer_correct": 0,
            "answer_acc": 0.0,
            "answer": "",
            "latency_ms": 0.0,
        }

        if with_answer:
            cfg = db.get_settings()
            response = await answer_once(
                question=case["question"],
                hits=hits,
                temperature=0.1,
                blocked=outcome.blocked,
                blocked_best=outcome.blocked_best,
                threshold=float(cfg["no_answer_threshold"]),
            )
            cited = [c["doc_title"] for c in response["citations"]]
            answered = response["answer_status"] == "answered"
            result.update(
                {
                    "answer": response["content"],
                    "cited_docs": list(dict.fromkeys(cited)),
                    "answered": 1 if answered else 0,
                    "citation_ok": (
                        len([t for t in cited if _title_matches(t, expected)]) / len(cited)
                        if cited
                        else 0.0
                    ),
                    "no_answer_correct": (
                        (0 if answered else 1)
                        if category in _REFUSE_CATEGORIES
                        else (1 if answered else 0)
                    ),
                    "answer_acc": _coverage(response["content"], points) if answered else 0.0,
                }
            )
            # 事实校验：只看答案真正引用到的切片，避免「引 [1] 用 [3] 的数字」
            if answered:
                cited_ids = {c["chunk_id"] for c in response["citations"]}
                cited_texts = [h.content for h in hits if h.chunk_id in cited_ids]
                missing = unsupported_facts(response["content"], cited_texts)
                result["verify"] = {
                    "checked": 1,
                    "cited_chunks": len(cited_texts),
                    "unsupported": missing,
                }
        result["data_issues"] = collect_data_issues(expected, retrieved_docs, documents)
        result["failure_reasons"] = _failure_reasons(result, expected, points, answerable)
        result["suggestions"] = suggest_for(result, result["data_issues"])
        result["action"] = None
        result["suggested_owner"] = primary_owner(result, result["suggestions"])
        result["latency_ms"] = (time.time() - started) * 1000
        return result


async def run_eval(top_k: int = 5, mode: str = "hybrid", with_answer: bool = True) -> dict[str, Any]:
    cases = db.list_eval_cases(enabled_only=True)
    if not cases:
        raise ValueError("没有启用的评测用例，请先添加")

    run_id = db.create_eval_run(
        name="默认评测集",
        params={"top_k": top_k, "mode": mode, "with_answer": with_answer},
        total=len(cases),
    )
    sem = asyncio.Semaphore(2)
    # 数据问题诊断要看全量文档（含草稿/已下架/被替代），失效文档不会出现在检索结果里
    documents = db.list_documents()
    results = await asyncio.gather(
        *[_eval_case(case, top_k, mode, with_answer, sem, documents) for case in cases]
    )

    for item in results:
        db.add_eval_result(run_id, item)

    answerable = [r for r in results if r["category"] not in _REFUSE_CATEGORIES]
    # 没配期望文档 / 要点时无法判命中，只统计能判分的用例，避免把「没标准」算成「没召回」
    measured = [r for r in answerable if r["configured"]]
    no_answer_cases = [r for r in results if r["category"] in _REFUSE_CATEGORIES]
    answered_answerable = [r for r in answerable if r["answered"]]
    answered_with_cite = [r for r in results if r["answered"] and r["cited_docs"]]

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    expected_hits = [
        len([t for t in r["cited_docs"] if _title_matches(t, r["expected_docs"])])
        / len(r["expected_docs"])
        for r in answered_with_cite
        if r["expected_docs"]
    ]

    metrics = {
        "recall_at_k": mean([float(r["doc_hit"]) for r in measured]),
        "hit_rate": mean([float(r["hit"]) for r in measured]),
        "mrr": mean([float(r["mrr"]) for r in measured]),
        "scored_total": float(len(measured)),
        "citation_precision": mean([float(r["citation_ok"]) for r in answered_with_cite]) if with_answer else None,
        "citation_recall": mean(expected_hits) if with_answer else None,
        "no_answer_accuracy": mean([float(r["no_answer_correct"]) for r in no_answer_cases]) if with_answer else None,
        "answer_accuracy": mean([float(r["answer_acc"]) for r in answered_answerable]) if with_answer else None,
        "avg_latency_ms": mean([float(r["latency_ms"]) for r in results]),
    }
    db.finish_eval_run(run_id, metrics)

    return {
        "run": db.get_eval_run(run_id),
        "results": db.eval_results(run_id),
    }
