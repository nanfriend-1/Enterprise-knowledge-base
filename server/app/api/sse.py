"""SSE 响应工具。"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def format_event(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


async def sse_stream(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
    try:
        async for item in events:
            yield format_event(item["event"], item.get("data", {}))
    except Exception as exc:
        yield format_event("error", {"message": str(exc)})
