#!/usr/bin/env python
"""实时查看切片流水日志（把 app.jsonl 的 JSON 渲染成一行一条的可读输出）。

用法：
    cd server
    ./.venv/bin/python scripts/watch_log.py            # 跟随模式：先打印已有，再实时追加
    ./.venv/bin/python scripts/watch_log.py --once     # 只看已有，不跟随
    ./.venv/bin/python scripts/watch_log.py --doc doc_xxxx   # 只看某个文档
    ./.venv/bin/python scripts/watch_log.py --event ingest  # 只看 ingest.* 事件

退出：Ctrl + C
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parents[1] / "data" / "logs" / "app.jsonl"

# 每个阶段最该关注的字段，按顺序展示；其余字段折叠
STAGE_FIELDS = {
    "locate": ["size_bytes"],
    "parse": ["blocks", "headings", "tables", "paragraphs", "chars"],
    "chunk": ["chunks", "min_chars", "avg_chars", "max_chars", "sections", "pages"],
    "embed": ["batch", "batches", "items", "dim", "ok"],
    "store": ["chunks_written", "fts_rows"],
    "ready": ["content_md_chars"],
}


def _fmt(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def render(payload: dict) -> str:
    event = payload.get("event", "")
    ts = payload.get("ts", "")
    clock = ts[11:19] if len(ts) >= 19 else ts
    doc = (payload.get("doc_id") or "")[:16]
    stage = payload.get("stage", "")

    if event == "ingest.stage":
        ms = payload.get("ms")
        order = STAGE_FIELDS.get(stage, [])
        shown = {k: payload[k] for k in order if k in payload}
        extra = {
            k: v
            for k, v in payload.items()
            if k not in {"event", "ts", "level", "doc_id", "stage", "ms", "sample", "longest"} and k not in shown
        }
        parts = [f"{k}={_fmt(v)}" for k, v in shown.items()]
        parts += [f"{k}={_fmt(v)}" for k, v in extra.items()]
        line = f"{clock}  {stage:<7} {ms:>7.1f}ms   " + "  ".join(parts)
        # 样例单独换行缩进，方便读内容长相
        for item in payload.get("sample") or []:
            if isinstance(item, dict):
                line += (
                    f"\n{' ' * 11}└ seq={item.get('seq', '-')} "
                    f"[{item.get('section') or '无章节'}] "
                    f"{item.get('chars')}字  {item.get('text')}"
                )
            else:
                line += f"\n{' ' * 11}└ {item}"
        longest = payload.get("longest")
        if isinstance(longest, dict):
            line += f"\n{' ' * 11}└ 最长块 seq={longest.get('seq')} [{longest.get('section')}] {longest.get('chars')}字"
        return line

    if event == "ingest.start":
        return (
            f"{clock}  ▶ 开始  {doc}  {payload.get('title', '')}  "
            f"status={payload.get('status')}  acl={payload.get('acl_configured')}"
        )
    if event == "ingest.done":
        return f"{clock}  ✓ 完成  {doc}  chunks={payload.get('chunks')}  总耗时 {payload.get('total_ms')}ms"
    if event == "ingest.failed":
        return f"{clock}  ✗ 失败  {doc}  stage={stage}  {payload.get('error')}"

    # 其他事件：原样输出关键字段
    rest = {k: v for k, v in payload.items() if k not in {"event", "ts", "level"}}
    body = "  ".join(f"{k}={_fmt(v)}" for k, v in rest.items())
    return f"{clock}  {event:<12} {body}"


def follow(path: Path, doc_filter: str | None, event_filter: str | None, once: bool) -> None:
    if not path.exists():
        raise SystemExit(f"日志还不存在：{path}\n先在页面上点一次「开启切片」，或跑 trace_pipeline.py")

    print(f"日志：{path}")
    print(f"筛选：doc={doc_filter or '全部'}  event={event_filter or '*'}    （Ctrl+C 退出）")
    print("-" * 100)

    with path.open("r", encoding="utf-8") as fh:
        for raw in fh:
            emit(raw, doc_filter, event_filter)
        if once:
            return
        while True:
            line = fh.readline()
            if line:
                emit(line, doc_filter, event_filter)
            else:
                time.sleep(0.3)


def emit(raw: str, doc_filter: str | None, event_filter: str | None) -> None:
    raw = raw.strip()
    if not raw:
        return
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return
    if doc_filter and doc_filter not in str(payload.get("doc_id", "")):
        return
    if event_filter and not str(payload.get("event", "")).startswith(event_filter):
        return
    print(render(payload), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="实时查看切片流水日志")
    parser.add_argument("--doc", help="只看包含该字符串的 doc_id")
    parser.add_argument("--event", help="只看以该前缀开头的事件，如 ingest / search")
    parser.add_argument("--once", action="store_true", help="只打印已有内容，不跟随")
    parser.add_argument("--clear", action="store_true", help="清空日志后退出（重启观察用）")
    args = parser.parse_args()

    if args.clear:
        LOG_FILE.write_text("", encoding="utf-8")
        print(f"已清空 {LOG_FILE}")
        return

    started = datetime.now().strftime("%H:%M:%S")
    print(f"开始观察 {started}")
    try:
        follow(LOG_FILE, args.doc, args.event, args.once)
    except KeyboardInterrupt:
        print("\n已停止观察")


if __name__ == "__main__":
    main()
