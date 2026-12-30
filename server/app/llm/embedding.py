"""向量化：可插拔的 embedding provider。

为什么抽象成 provider
--------------------
入库、人工修正、重建索引、换模型兼容性检查，四处都要「把文本变向量」。
以前 ark 与本地哈希写在一个函数里，调用方还要自己猜这批向量到底来自谁、
是什么维度。现在每个 provider 只负责一件事：给定文本，返回向量 + 模型名 + 维度。

两个内置实现
------------
- ark   ：火山方舟 embedding 接口，真正的语义向量。
- local ：中文二元组 / 英文词做 hashing trick，映射到 384 维并归一化；
          它是词法近似，不等同于语义向量，但让离线环境也能跑通整条链路。

降级规则
--------
选择 embedding 但调用失败时，这一批整体退回 local，并把 `degraded=True`
带给调用方。调用方据此记录实际模型名，避免「以为在用语义向量」。
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from dataclasses import dataclass

import httpx

from ..config import embedding_provider, settings
from ..rag.text import tokenize
from ..store import db

LOCAL_MODEL = "local-hash-384"
LOCAL_DIM = 384


@dataclass
class EmbeddingBatch:
    """一次批量向量化的结果，连同它真实的来源一起返回。"""

    vectors: list[list[float]]
    provider: str
    model: str
    dim: int
    degraded: bool = False

    def __bool__(self) -> bool:
        return bool(self.vectors)


@dataclass
class EmbeddingProvider:
    key: str
    model: str
    dim: int | None = None
    label: str = ""

    async def encode(self, texts: list[str]) -> EmbeddingBatch:  # pragma: no cover - 接口
        raise NotImplementedError

    def info(self) -> dict[str, object]:
        return {"provider": self.key, "model": self.model, "dim": self.dim, "label": self.label}


def _local_vector(text: str) -> list[float]:
    vec = [0.0] * LOCAL_DIM
    counts = Counter(tokenize(text))
    for token, tf in counts.items():
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % LOCAL_DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign * (1.0 + math.log(tf))
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


class LocalProvider(EmbeddingProvider):
    """本地词法向量：无网络、无额度，维度固定 384。"""

    def __init__(self) -> None:
        super().__init__(key="local", model=LOCAL_MODEL, dim=LOCAL_DIM, label="本地词法向量")

    async def encode(self, texts: list[str]) -> EmbeddingBatch:
        vectors = [_local_vector(t) for t in texts]
        return EmbeddingBatch(vectors, self.key, self.model, LOCAL_DIM)


class ArkProvider(EmbeddingProvider):
    """火山方舟 embedding：真实语义向量，失败整批退回本地词法。"""

    def __init__(self) -> None:
        super().__init__(key="ark", model=settings.embedding_model, dim=None, label="Embedding 语义向量")
        self._fallback = LocalProvider()

    async def _remote(self, texts: list[str]) -> list[list[float]] | None:
        url = f"{settings.ark.base_url.rstrip('/')}/embeddings"
        payload = {"model": settings.embedding_model, "input": texts}
        headers = {"Authorization": f"Bearer {settings.ark.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            return [item["embedding"] for item in data["data"]]
        except Exception:
            return None

    async def encode(self, texts: list[str]) -> EmbeddingBatch:
        vectors = await self._remote(texts)
        if vectors:
            dim = len(vectors[0]) if vectors else 0
            if dim:
                self.dim = dim
            return EmbeddingBatch(vectors, self.key, self.model, dim)
        # 整批退回本地，标记 degraded，调用方据此记录真实模型与维度
        batch = await self._fallback.encode(texts)
        batch.degraded = True
        return batch


def _selected_mode() -> str:
    try:
        return str(db.get_settings().get("embedding_mode") or "embedding")
    except Exception:
        return "embedding"


def get_provider(mode: str | None = None) -> EmbeddingProvider:
    """按当前设置或指定方案取 provider；local 与 embedding 是两种方案，不混用。"""
    return LocalProvider() if (mode or _selected_mode()) == "local" else ArkProvider()


def provider_name() -> str:
    """实际生效的向量来源：选 embedding 但没有 key 时只能用 local。"""
    if _selected_mode() == "local":
        return "local"
    return embedding_provider()


def info() -> dict[str, object]:
    name = provider_name()
    if name == "local":
        return {
            "provider": "local",
            "model": LOCAL_MODEL,
            "dim": LOCAL_DIM,
            "label": "本地词法向量",
            "selected_mode": _selected_mode(),
        }
    return {
        "provider": "ark",
        "model": settings.embedding_model,
        "dim": None,
        "label": "Embedding 语义向量",
        "selected_mode": _selected_mode(),
    }


async def embed_batch(texts: list[str], mode: str | None = None) -> EmbeddingBatch:
    """统一入口：批量向量化并带上真实来源信息。"""
    provider = get_provider(mode)
    if not texts:
        return EmbeddingBatch([], provider.key, provider.model, provider.dim or 0)
    return await provider.encode(texts)


async def embed_texts(texts: list[str], mode: str | None = None) -> list[list[float]]:
    """只关心向量的便捷写法；需要模型/维度时用 embed_batch。"""
    return (await embed_batch(texts, mode)).vectors


_cache: dict[str, list[float]] = {}


async def embed_query(text: str) -> list[float] | None:
    key = f"{provider_name()}::{_selected_mode()}::{text}"
    if key in _cache:
        return _cache[key]
    vectors = await embed_texts([text])
    if not vectors:
        return None
    _cache[key] = vectors[0]
    return _cache[key]


def clear_query_cache() -> None:
    """换模型后旧查询向量不再可比，清掉缓存。"""
    _cache.clear()
