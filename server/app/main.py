"""FastAPI 入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import chat, evals, feedback, knowledge, meta
from .config import settings
from .llm import embedding
from .llm.client import llm_info
from .store import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("hr_kb")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # 上次进程退出时没跑完的任务已失去执行者，标记失败，避免前端一直等
    interrupted = db.fail_stale_tasks()
    if interrupted:
        logger.warning("标记 %s 个中断任务为失败", interrupted)
    logger.info("LLM: %s | Embedding: %s", llm_info(), embedding.info())
    yield


app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins + ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

for module in (meta, chat, knowledge, feedback, evals):
    app.include_router(module.router)


@app.get("/")
async def index() -> dict[str, str]:
    return {"app": settings.app_name, "docs": "/docs", "health": "/api/health"}
