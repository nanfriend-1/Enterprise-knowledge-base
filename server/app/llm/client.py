"""大模型接入层：OpenAI 兼容协议（DeepSeek / 火山 Ark）。

只做一件事：流式补全。检索、引用、无答案策略都在 rag/answer.py 里，
离线时 answer.py 会走抽取式回答，不依赖这个模块。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator

import httpx

from ..config import ProviderConfig, settings
from ..store import db


class BaseLLM:
    name: str = "base"
    model: str = ""

    async def stream_chat(
        self, messages: list[dict[str, Any]], temperature: float = 0.2
    ) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError

    async def complete(self, messages: list[dict[str, Any]], temperature: float = 0.2) -> str:
        parts: list[str] = []
        async for event in self.stream_chat(messages, temperature):
            if event["type"] == "delta":
                parts.append(event["text"])
        return "".join(parts)


class OpenAICompatLLM(BaseLLM):
    def __init__(self, cfg: ProviderConfig) -> None:
        self.cfg = cfg
        self.name = cfg.name
        self.model = cfg.model

    async def stream_chat(self, messages, temperature=0.2):
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        headers = {"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"}

        started = time.time()
        content_parts: list[str] = []
        usage: dict[str, int] = {}

        attempt = 0
        while True:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
                    async with client.stream("POST", url, json=payload, headers=headers) as resp:
                        if resp.status_code >= 400:
                            body = (await resp.aread()).decode("utf-8", "ignore")[:500]
                            raise RuntimeError(f"模型接口 {resp.status_code}: {body}")
                        async for line in resp.aiter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data)
                            except json.JSONDecodeError:
                                continue
                            if chunk.get("usage"):
                                usage = {
                                    "prompt_tokens": chunk["usage"].get("prompt_tokens", 0),
                                    "completion_tokens": chunk["usage"].get("completion_tokens", 0),
                                }
                            for choice in chunk.get("choices", []):
                                delta = (choice.get("delta") or {}).get("content")
                                if delta:
                                    content_parts.append(delta)
                                    yield {"type": "delta", "text": delta}
            except (httpx.HTTPError, RuntimeError) as exc:
                attempt += 1
                if attempt > 1:
                    raise RuntimeError(str(exc)) from exc
                await asyncio.sleep(1.2)
                continue
            break

        yield {
            "type": "end",
            "content": "".join(content_parts),
            "usage": usage,
            "latency_ms": int((time.time() - started) * 1000),
            "model": self.model,
        }


def _desired_mode() -> str:
    try:
        return str(db.get_settings().get("llm_mode") or "online")
    except Exception:
        return "online"


def build_llm() -> BaseLLM | None:
    if _desired_mode() == "offline":
        return None
    mode = settings.provider_mode
    if mode in {"auto", "deepseek"} and settings.deepseek.ready:
        return OpenAICompatLLM(settings.deepseek)
    if mode in {"auto", "ark"} and settings.ark.ready:
        return OpenAICompatLLM(settings.ark)
    return None


_llm: BaseLLM | None = None
_built = False


def get_llm() -> BaseLLM | None:
    global _llm, _built
    if not _built:
        _llm = build_llm()
        _built = True
    return _llm


def reset_llm() -> None:
    global _llm, _built
    _llm = None
    _built = False


def llm_info() -> dict[str, Any]:
    llm = get_llm()
    return {
        "provider": llm.name if llm else "offline",
        "model": llm.model if llm else "extractive-offline",
        "mode": "online" if llm else "offline",
        "selected_mode": _desired_mode(),
    }
