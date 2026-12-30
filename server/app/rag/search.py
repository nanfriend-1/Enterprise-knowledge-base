"""检索层：ACL 过滤 → 关键词 BM25 + 向量 → 加权 RRF → 重排。

顺序必须是「先权限、后召回」：无权访问的文档不进入候选池，
既不会污染 top-k，也不会把内容送进模型上下文。
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import Any

from ..llm.embedding import embed_query
from ..security import acl
from ..store import db
from .rerank import _segments, rerank
from .text import tokenize


@dataclass
class Retrieved:
    chunk_id: str
    document_id: str
    doc_title: str
    collection_id: str
    version: str
    effective_date: str
    security_level: str
    department: str
    section: str
    page_no: int | None
    content: str
    score: float = 0.0
    matched_by: str = "hybrid"
    keyword_score: float = 0.0
    vector_score: float = 0.0
    rerank_score: float = 0.0
    final_score: float = 0.0
    authority: int = 50
    allowed: bool = True

    def to_dict(self, with_content: bool = True) -> dict[str, Any]:
        data = {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "doc_title": self.doc_title,
            "collection_id": self.collection_id,
            "version": self.version,
            "effective_date": self.effective_date,
            "security_level": self.security_level,
            "department": self.department,
            "section": self.section,
            "page_no": self.page_no,
            "score": round(self.score, 4),
            "rerank_score": round(self.rerank_score, 4),
            "final_score": round(self.final_score or self.rerank_score, 4),
            "authority": self.authority,
            "keyword_score": round(self.keyword_score, 4),
            "vector_score": round(self.vector_score, 4),
            "matched_by": self.matched_by,
            "allowed": self.allowed,
            "snippet": self.content[:240].replace("\n", " "),
        }
        if with_content:
            data["content"] = self.content
        return data


@dataclass
class SearchOutcome:
    results: list[Retrieved]
    mode: str
    candidates: int = 0
    blocked: int = 0
    blocked_best: float = 0.0
    keyword_hits: int = 0
    vector_hits: int = 0
    top_score: float = 0.0
    latency_ms: int = 0
    trace: dict[str, Any] = field(default_factory=dict)


def _doc_filter(collection_id: str | None) -> tuple[str, tuple[Any, ...]]:
    if collection_id:
        return " AND d.collection_id=?", (collection_id,)
    return "", ()


def _keyword_search(query: str, limit: int, collection_id: str | None) -> list[Retrieved]:
    tokens: list[str] = []
    for t in tokenize(query):
        if t not in tokens:
            tokens.append(t)
    if not tokens:
        return []
    expr = " OR ".join(f'"{t}"' for t in tokens[:48])
    extra, params = _doc_filter(collection_id)
    # 列权重：标题 8 / 章节 4 / 正文 1。FTS5 的 bm25 返回负值，权重越大越优先
    sql = f"""
        SELECT c.id, c.document_id, c.section, c.page_no, c.content,
               d.title, d.collection_id, d.version, d.effective_date, d.security_level, d.department,
               COALESCE(d.authority, 50) AS authority,
               bm25(chunks_fts, 8.0, 4.0, 1.0) AS rank
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.chunk_id
        JOIN documents d ON d.id = c.document_id
        WHERE chunks_fts MATCH ? AND d.status='published' AND COALESCE(c.excluded, 0)=0{extra}
        ORDER BY rank
        LIMIT ?
    """
    try:
        rows = db.rows(sql, (expr, *params, limit))
    except Exception:
        return []
    if not rows:
        return []
    best = max(-r["rank"] for r in rows) or 1.0
    return [
        Retrieved(
            chunk_id=r["id"],
            document_id=r["document_id"],
            doc_title=r["title"],
            collection_id=r["collection_id"] or "",
            version=r["version"] or "",
            effective_date=r["effective_date"] or "",
            security_level=r["security_level"] or "internal",
            department=r["department"] or "全公司",
            section=r["section"] or "",
            page_no=r["page_no"],
            content=r["content"],
            score=max(0.0, -r["rank"]) / best,
            keyword_score=max(0.0, -r["rank"]) / best,
            authority=r["authority"] or 50,
            matched_by="keyword",
        )
        for r in rows
    ]


def _exact_search(query: str, limit: int, collection_id: str | None) -> list[Retrieved]:
    """章节/标题精确匹配兜底：问句里出现「转正流程」这类小标题时，保证召回。"""
    segs = sorted([s for s in _segments(query) if len(s) >= 2], key=len, reverse=True)[:3]
    if not segs:
        return []
    extra, params = _doc_filter(collection_id)
    found: dict[str, dict[str, Any]] = {}
    for seg in segs:
        sql = f"""
            SELECT c.id, c.document_id, c.section, c.page_no, c.content,
                   d.title, d.collection_id, d.version, d.effective_date, d.security_level, d.department,
                   COALESCE(d.authority, 50) AS authority
            FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE d.status='published' AND COALESCE(c.excluded, 0)=0 AND (c.section LIKE ? OR d.title LIKE ?){extra}
            LIMIT ?
        """
        try:
            rows = db.rows(sql, (f"%{seg}%", f"%{seg}%", *params, limit))
        except Exception:
            continue
        for r in rows:
            found.setdefault(r["id"], r)
        if len(found) >= limit:
            break
    scored = [
        Retrieved(
            chunk_id=r["id"],
            document_id=r["document_id"],
            doc_title=r["title"],
            collection_id=r["collection_id"] or "",
            version=r["version"] or "",
            effective_date=r["effective_date"] or "",
            security_level=r["security_level"] or "internal",
            department=r["department"] or "全公司",
            section=r["section"] or "",
            page_no=r["page_no"],
            content=r["content"],
            score=1.0,
            authority=r["authority"] or 50,
            matched_by="exact",
        )
        for r in found.values()
    ][:limit]
    return scored


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _vector_search(query_vec: list[float], limit: int, collection_id: str | None) -> list[Retrieved]:
    extra, params = _doc_filter(collection_id)
    sql = f"""
        SELECT c.id, c.document_id, c.section, c.page_no, c.content, c.embedding,
               d.title, d.collection_id, d.version, d.effective_date, d.security_level, d.department,
               COALESCE(d.authority, 50) AS authority
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.embedding IS NOT NULL AND d.status='published' AND COALESCE(c.excluded, 0)=0{extra}
    """
    scored: list[tuple[float, dict[str, Any]]] = []
    for r in db.rows(sql, params):
        try:
            vec = json.loads(r["embedding"])
        except (TypeError, json.JSONDecodeError):
            continue
        sim = _cosine(query_vec, vec)
        if sim > 0:
            scored.append((sim, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        Retrieved(
            chunk_id=r["id"],
            document_id=r["document_id"],
            doc_title=r["title"],
            collection_id=r["collection_id"] or "",
            version=r["version"] or "",
            effective_date=r["effective_date"] or "",
            security_level=r["security_level"] or "internal",
            department=r["department"] or "全公司",
            section=r["section"] or "",
            page_no=r["page_no"],
            content=r["content"],
            score=float(sim),
            vector_score=float(sim),
            authority=r["authority"] or 50,
            matched_by="vector",
        )
        for sim, r in scored[:limit]
    ]


def _weighted_rrf(
    result_sets: list[tuple[list[Retrieved], float]], k: int = 60
) -> list[Retrieved]:
    merged: dict[str, Retrieved] = {}
    scores: dict[str, float] = {}
    paths: dict[str, set[str]] = {}
    for results, weight in result_sets:
        if weight <= 0:
            continue
        for rank, item in enumerate(results, start=1):
            merged.setdefault(item.chunk_id, item)
            paths.setdefault(item.chunk_id, set()).add(item.matched_by)
            scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + weight / (k + rank)

    for cid, item in merged.items():
        item.score = scores[cid]
        marks = paths.get(cid, set())
        item.matched_by = "hybrid" if len(marks) > 1 else next(iter(marks), "hybrid")
    ordered = sorted(merged.values(), key=lambda x: x.score, reverse=True)
    if ordered:
        best = ordered[0].score or 1.0
        for item in ordered:
            item.score = item.score / best
    return ordered


async def search(
    query: str,
    *,
    user: dict[str, Any],
    top_k: int | None = None,
    mode: str | None = None,
    collection_id: str | None = None,
    apply_acl: bool = True,
    rerank_mode: str | None = None,
) -> SearchOutcome:
    started = time.time()
    cfg = db.get_settings()
    query = (query or "").strip()
    top_k = int(top_k or cfg["top_k"])
    mode = mode or str(cfg["retrieval_mode"])
    rerank_mode = rerank_mode or str(cfg["rerank_mode"])

    if not query:
        return SearchOutcome(results=[], mode=mode, latency_ms=0)

    pool = max(top_k * 6, int(cfg["rerank_candidates"]))
    keyword_hits = _keyword_search(query, pool, collection_id) if mode in {"hybrid", "keyword"} else []
    vector_hits: list[Retrieved] = []
    if mode in {"hybrid", "vector"}:
        vec = await embed_query(query)
        if vec:
            vector_hits = _vector_search(vec, pool, collection_id)
    exact_hits = _exact_search(query, max(top_k * 2, 10), collection_id) if mode in {"hybrid", "keyword", "vector"} else []

    if mode == "keyword":
        fused = _weighted_rrf([(keyword_hits, 0.8), (exact_hits, 0.5)]) or keyword_hits
    elif mode == "vector":
        fused = _weighted_rrf([(vector_hits, 0.8), (exact_hits, 0.5)]) or vector_hits
    else:
        fused = _weighted_rrf(
            [
                (keyword_hits, float(cfg["keyword_weight"])),
                (vector_hits, float(cfg["vector_weight"])),
                (exact_hits, 0.5),
            ]
        )

    # ACL：候选池按权限过滤，记录被挡掉的数量用于提示
    allowed_ids = acl.visible_ids(user) if apply_acl else None
    kept: list[Retrieved] = []
    blocked_items: list[Retrieved] = []
    for item in fused:
        ok = True if allowed_ids is None else item.document_id in allowed_ids
        item.allowed = ok
        if ok:
            kept.append(item)
        else:
            blocked_items.append(item)

    blocked = len(blocked_items)
    candidates = len(fused)
    # 重排：候选池内做词法/LLM 相关性打分，再截断 top_k
    keep_n = max(int(cfg["rerank_candidates"]), top_k)
    await rerank(query, kept[:keep_n], mode=rerank_mode)
    # 对「被权限挡住的高分候选」也打分，用于识别「答案存在但无权查看」
    blocked_best = 0.0
    if blocked_items:
        await rerank(query, blocked_items[:8], mode="heuristic")
        blocked_best = max(item.rerank_score for item in blocked_items[:8])

    if rerank_mode != "off":
        kept.sort(key=lambda x: x.rerank_score, reverse=True)
    else:
        for item in kept:
            item.rerank_score = item.score
        kept.sort(key=lambda x: x.score, reverse=True)

    min_score = float(cfg["min_score"])
    if min_score > 0:
        kept = [item for item in kept if item.rerank_score >= min_score]

    # 权威度加成：只做 ±boost 的微调，authority=50 完全中性，不改变召回范围。
    # 用于「同名不同版本」「制度 vs 通知」同时命中时把正式文件顶上去。
    boost = float(cfg.get("authority_boost") or 0.0)
    for item in kept:
        factor = 1.0 + boost * (float(item.authority or 50) - 50.0) / 50.0
        item.final_score = item.rerank_score * factor
    if boost > 0:
        kept.sort(key=lambda x: (x.final_score, x.rerank_score), reverse=True)
    else:
        for item in kept:
            item.final_score = item.rerank_score

    top = kept[:top_k]
    latency = int((time.time() - started) * 1000)
    trace = {
        "mode": mode,
        "rerank_mode": rerank_mode,
        "keyword_hits": len(keyword_hits),
        "vector_hits": len(vector_hits),
        "candidates": candidates,
        "blocked": blocked,
        "blocked_best": round(blocked_best, 4),
        "authority_boost": boost,
        "latency_ms": latency,
        "scores": [
            {
                "chunk_id": item.chunk_id,
                "doc": item.doc_title,
                "section": item.section,
                "fusion": round(item.score, 4),
                "rerank": round(item.rerank_score, 4),
                "authority": item.authority,
                "final": round(item.final_score, 4),
            }
            for item in top
        ],
    }
    return SearchOutcome(
        results=top,
        mode=mode,
        candidates=candidates,
        blocked=blocked,
        blocked_best=blocked_best,
        keyword_hits=len(keyword_hits),
        vector_hits=len(vector_hits),
        top_score=top[0].rerank_score if top else 0.0,
        latency_ms=latency,
        trace=trace,
    )
