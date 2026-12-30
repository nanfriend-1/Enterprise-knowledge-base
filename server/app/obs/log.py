"""结构化日志：一行一条 JSON，用于观察入库与检索流水。

输出位置：
- 控制台（在 uvicorn 日志里能直接看到）
- server/data/logs/app.jsonl（每行一个 JSON，可 jq / grep 过滤）

用法：
    from ..obs.log import log_event, preview
    log_event("ingest.stage", doc_id=doc_id, stage="parse", ms=12, blocks=78)

设计约定：
- event 用「模块.动作」命名，便于按前缀过滤：ingest.* / search.* / chat.*
- 正文类字段一律先过 preview() 截断，避免日志里出现整篇制度全文
- 不做日志轮转，本地调试够用；生产可换 RotatingFileHandler
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

_LOG_DIR = Path(__file__).resolve().parents[2] / "data" / "logs"
_LOG_FILE = _LOG_DIR / "app.jsonl"
_TEXT_LIMIT = 240


def preview(text: Any, n: int = 80) -> str:
    """把任意文本压成单行摘要，用于日志里看内容长相。"""
    flat = " ".join(str(text or "").split())
    return flat[:n] + ("…" if len(flat) > n else "")


def _trim(value: Any, limit: int = _TEXT_LIMIT) -> Any:
    """截断过长的字符串/列表，避免单个字段撑爆日志行。"""
    if isinstance(value, str):
        flat = value.replace("\n", "⏎")
        return flat[:limit] + ("…" if len(flat) > limit else "")
    if isinstance(value, (list, tuple)):
        return [_trim(v, limit) for v in value]
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in value.items()}
    return value


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}) or {})
        return json.dumps(payload, ensure_ascii=False, default=str)


def _build_logger() -> logging.Logger:
    logger = logging.getLogger("hrkb")
    if logger.handlers:          # 已被初始化过，直接复用
        return logger
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    logger.propagate = False
    formatter = _JsonFormatter()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    logger.addHandler(stream)

    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(_LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # 只读环境下降级为仅控制台，不影响业务
        pass
    return logger


logger = _build_logger()


def log_event(event: str, level: str = "info", **fields: Any) -> None:
    """写一条结构化事件。fields 里不要放整篇正文，用 preview() 压一下。"""
    logger.log(
        getattr(logging, level.upper(), logging.INFO),
        event,
        extra={"fields": _trim(fields)},
    )
