"""换向量模型前的兼容性检查。

直接换模型的风险
----------------
库里的向量是旧模型算的，查询向量是新模型算的。两者维度不同就无法比较，
维度相同也可能不在同一个语义空间，硬切会让召回质量静默变差。
所以先抽样：用候选方案重算一小批已有切片，和库里的旧向量比一比。

判据（与 RAGFlow 的思路一致）
----------------------------
- 维度必须一致；
- 平均余弦相似度 >= 0.9 视为可兼容，可直接只重建向量；
- 低于阈值或维度不同，提示需要重新切片/重建，而不是悄悄切换。
"""

from __future__ import annotations

import json
import math
from typing import Any

from ..llm.embedding import embed_batch
from ..store import db

COMPAT_THRESHOLD = 0.9


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def check_compatibility(mode: str, sample: int = 20) -> dict[str, Any]:
    items = db.sample_chunks_with_embedding(sample)
    stats = db.embedding_stats()

    if not items:
        return {
            "sampled": 0,
            "compatible": True,
            "avg_similarity": None,
            "threshold": COMPAT_THRESHOLD,
            "message": "库内还没有向量，切换后可直接重建",
            "stats": stats,
        }

    batch = await embed_batch([f"{c.get('section') or ''}\n{c['content']}" for c in items], mode=mode)

    sims: list[float] = []
    dim_mismatch = 0
    old_dims: set[int] = set()
    old_models: set[str] = set()
    for chunk, new_vec in zip(items, batch.vectors):
        try:
            old_vec = json.loads(chunk["embedding"])
        except (TypeError, json.JSONDecodeError):
            continue
        old_dims.add(chunk.get("embedding_dim") or len(old_vec))
        old_models.add(chunk.get("embedding_model") or "历史未记录")
        if len(old_vec) != len(new_vec):
            dim_mismatch += 1
            continue
        sims.append(_cosine(old_vec, new_vec))

    avg = round(sum(sims) / len(sims), 4) if sims else None
    compatible = dim_mismatch == 0 and avg is not None and avg >= COMPAT_THRESHOLD
    if dim_mismatch:
        message = (
            f"维度不一致（旧 {sorted(old_dims)} 维 / 新 {batch.dim} 维），"
            "切换后必须重建向量，否则新旧向量无法比较"
        )
    elif avg is None:
        message = "抽样比对失败，建议切换后直接重建向量"
    elif compatible:
        message = f"平均相似度 {avg}，与现有向量兼容，切换后只需重算向量"
    else:
        message = (
            f"平均相似度 {avg} 低于 {COMPAT_THRESHOLD}，新旧向量不在同一语义空间，"
            "建议切换后重新切片并重建向量"
        )

    return {
        "sampled": len(items),
        "compatible": compatible,
        "avg_similarity": avg,
        "threshold": COMPAT_THRESHOLD,
        "dim_mismatch": dim_mismatch,
        "old_models": sorted(old_models),
        "old_dims": sorted(old_dims),
        "new_model": batch.model,
        "new_dim": batch.dim,
        "degraded": batch.degraded,
        "message": message,
        "stats": stats,
    }
