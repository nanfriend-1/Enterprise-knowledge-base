"""集中配置：环境变量负责密钥与模型，数据库负责检索/切片运行参数。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

SERVER_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(SERVER_ROOT / ".env")

DATA_DIR = SERVER_ROOT / "data"
KNOWLEDGE_DIR = Path(os.getenv("KNOWLEDGE_DIR", DATA_DIR / "knowledge"))
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", DATA_DIR / "uploads"))
EVAL_DIR = DATA_DIR / "eval"
# v2 使用独立数据库，保留旧 Agent 版数据不动，方便对比与回滚
DB_PATH = Path(os.getenv("DB_PATH", DATA_DIR / "hr_kb_v2.sqlite3"))

for _d in (DATA_DIR, KNOWLEDGE_DIR, UPLOAD_DIR, EVAL_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


@dataclass(frozen=True)
class ProviderConfig:
    """一个 OpenAI 兼容的大模型接入点。"""

    name: str
    base_url: str
    api_key: str
    model: str

    @property
    def ready(self) -> bool:
        return bool(self.api_key and self.model)


@dataclass
class Settings:
    app_name: str = "企业知识库"
    version: str = "1.0.0"

    provider_mode: str = field(default_factory=lambda: _env("LLM_PROVIDER", "auto").lower())
    deepseek: ProviderConfig = field(
        default_factory=lambda: ProviderConfig(
            name="deepseek",
            base_url=_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            api_key=_env("DEEPSEEK_API_KEY"),
            model=_env("DEEPSEEK_MODEL", "deepseek-chat"),
        )
    )
    ark: ProviderConfig = field(
        default_factory=lambda: ProviderConfig(
            name="ark",
            base_url=_env("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            api_key=_env("ARK_API_KEY"),
            model=_env("ARK_MODEL", "doubao-seed-1-6-250615"),
        )
    )

    # ark：真实语义向量；local：本地词法哈希向量（离线可用，保证混合检索链路能跑）
    embedding_provider: str = field(
        default_factory=lambda: (
            "off" if _env("EMBEDDING_ENABLED", "auto").lower() == "off"
            else ("ark" if _env("ARK_API_KEY") else "local")
        )
    )
    embedding_model: str = field(
        default_factory=lambda: _env("ARK_EMBEDDING_MODEL", "doubao-embedding-text-240715")
    )

    cors_origins: list[str] = field(
        default_factory=lambda: [
            o.strip()
            for o in _env("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
            if o.strip()
        ]
    )


settings = Settings()


def embedding_provider() -> str:
    """实际生效的向量方案：off 时退回 local，保证检索链路一致。"""
    if settings.embedding_provider == "ark" and settings.ark.api_key:
        return "ark"
    return "local"


# 检索 / 切片默认值：可在前端「设置」里覆盖，写进 settings 表
AGENT_DEFAULTS: dict[str, object] = {
    # 检索
    "top_k": 5,
    "retrieval_mode": "hybrid",  # hybrid | keyword | vector
    "vector_weight": 0.5,
    "keyword_weight": 0.5,
    "rerank_mode": "heuristic",  # heuristic | llm | off
    "rerank_candidates": 20,
    "min_score": 0.0,
    "no_answer_threshold": 0.35,
    # 权威度加成：authority=50 中性，100 最多 +boost，0 最多 -boost
    "authority_boost": 0.15,
    # 切片
    "chunk_size": 480,
    "chunk_overlap": 80,
    # 生成
    "temperature": 0.2,
    "max_context_chunks": 6,
    "answer_language": "zh",
    # 模型接入（可在设置页切换）
    "llm_mode": "online",  # online | offline
    "embedding_mode": "embedding",  # embedding | local
}
