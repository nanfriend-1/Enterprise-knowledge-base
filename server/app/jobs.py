"""后台任务：把「解析切片向量化」这类长动作移出请求线程。

为什么用线程 + 独立事件循环
--------------------------
切片和向量化要调外部模型，几十片就可能跑上十几秒。放在请求里同步等待，
前端只能干转 loading，也没法看阶段进度。这里起一个 daemon 线程，
每次任务在自己的 asyncio 循环里跑，任务状态写进 tasks 表，前端轮询即可。

为什么单线程串行
----------------
SQLite 写入和 FTS 重建对并发不友好；串行还能避免同一文档被两个任务同时改。
"""

from __future__ import annotations

import asyncio
import queue
import threading
import traceback
from typing import Any, Callable

from .obs.log import log_event
from .store import db

Queue = "queue.Queue[dict[str, Any]]"
_queue: queue.Queue[dict[str, Any]] = queue.Queue()
_worker: threading.Thread | None = None
_start_lock = threading.Lock()


def _ensure_worker() -> None:
    global _worker
    with _start_lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_loop, name="kb-task-worker", daemon=True)
        _worker.start()


def submit(
    kind: str,
    title: str,
    target_id: str | None,
    runner: Callable[[Callable[..., None]], Any],
) -> dict[str, Any]:
    """登记任务并排队。runner(on_progress) 是一个协程工厂。"""
    task = db.create_task(kind, target_id, title)
    _ensure_worker()
    _queue.put({"task_id": task["id"], "kind": kind, "target_id": target_id, "runner": runner})
    return task


def pending_count() -> int:
    return _queue.qsize()


def _loop() -> None:
    while True:
        job = _queue.get()
        try:
            asyncio.run(_run(job))
        except Exception:  # worker 线程不能因为单个任务崩掉
            log_event("task.worker_error", level="error", error=traceback.format_exc()[:800])
        finally:
            _queue.task_done()


async def _run(job: dict[str, Any]) -> None:
    task_id: str = job["task_id"]

    def on_progress(stage: str, label: str, done: int = 0, total: int = 0) -> None:
        db.update_task(
            task_id,
            {
                "status": "running",
                "stage": stage,
                "stage_label": label,
                "progress_done": int(done),
                "progress_total": int(total),
            },
        )

    db.update_task(task_id, {"status": "running", "stage": "start", "stage_label": "开始处理"})
    try:
        result = await job["runner"](on_progress)
        total = result.get("total") if isinstance(result, dict) else None
        db.update_task(
            task_id,
            {
                "status": "done",
                "stage": "done",
                "stage_label": "已完成",
                "progress_done": total or 1,
                "progress_total": total or 1,
                "result": result if isinstance(result, dict) else {"value": result},
            },
        )
        log_event("task.done", task_id=task_id, kind=job["kind"])
    except Exception as exc:
        db.update_task(
            task_id,
            {
                "status": "failed",
                "stage": "failed",
                "stage_label": "失败",
                "error": str(exc)[:500],
            },
        )
        log_event("task.failed", level="error", task_id=task_id, kind=job["kind"], error=str(exc)[:300])
