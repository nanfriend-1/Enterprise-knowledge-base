#!/usr/bin/env python3
"""一键清空本地演示数据，保留可运行的最小种子。

用法（在 server/ 目录下执行）：
    ./.venv/bin/python scripts/reset_data.py             # 清空业务数据 + 上传文件，重建三个角色账号
    ./.venv/bin/python scripts/reset_data.py --dry-run   # 只统计当前数据量，不删除任何东西
    ./.venv/bin/python scripts/reset_data.py --purge-config  # 连检索/切片/模型参数也恢复默认

清理范围：
    - SQLite（默认 server/data/hr_kb_v2.sqlite3）里的业务表
    - server/data/uploads/ 里上传的原文件
    - server/data/knowledge/ 里的知识文件

保留：
    - 3 个演示角色账号（普通员工 / 管理员 / 超级管理员，不带人名），清空后自动重建
    - 集合不预置，清空后由超级管理员按需创建
    - settings 表里的检索与切片参数（除非加 --purge-config）
    - .env 里的模型密钥配置
    - 旧版 hr_kb.sqlite3，不做处理
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_ROOT))

from app.config import DB_PATH, KNOWLEDGE_DIR, UPLOAD_DIR  # noqa: E402

# 子表在前，父表在后，避免外键/引用顺序问题
BUSINESS_TABLES = [
    "citations",
    "messages",
    "conversations",
    "feedbacks",
    "chunks_fts",
    "chunks",
    "document_acl",
    "eval_results",
    "eval_runs",
    "eval_cases",
    "documents",
    "users",
    "collections",
]


def count_rows(conn: sqlite3.Connection, table: str) -> int | None:
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.OperationalError:
        return None


def snapshot(conn: sqlite3.Connection, tables: list[str]) -> dict[str, int | None]:
    return {t: count_rows(conn, t) for t in tables}


def fmt(snap: dict[str, int | None]) -> str:
    parts = [f"{k}={v}" for k, v in snap.items() if v]
    return ", ".join(parts) if parts else "空"


def clear_dir(path: Path) -> int:
    if not path.exists():
        return 0
    n = 0
    for item in path.iterdir():
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
        n += 1
    return n


def main() -> int:
    parser = argparse.ArgumentParser(description="清空本地知识库演示数据")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不删除")
    parser.add_argument("--purge-config", action="store_true", help="同时重置检索/切片/模型参数")
    args = parser.parse_args()

    if not DB_PATH.exists():
        print(f"[!] 数据库不存在：{DB_PATH}")
        print("    后端首次启动会自动建库，直接启动后端即可。")
        return 1

    tables = BUSINESS_TABLES + (["settings"] if args.purge_config else [])
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")

    before = snapshot(conn, tables)
    print(f"数据库：{DB_PATH}")
    print(f"清理前：{fmt(before)}")
    uploads = sorted(p.name for p in UPLOAD_DIR.glob("*")) if UPLOAD_DIR.exists() else []
    print(f"上传文件：{len(uploads)} 个")

    if args.dry_run:
        conn.close()
        print("--dry-run：未删除任何数据。")
        return 0

    try:
        with conn:  # 单事务，中途失败整体回滚
            for t in tables:
                conn.execute(f"DELETE FROM {t}")
    except sqlite3.OperationalError as exc:
        conn.close()
        print(f"[!] 清理失败：{exc}")
        print("    若提示 database is locked，先停掉后端（Ctrl+C 或 kill 占用 8001 的进程）再跑一次。")
        return 1

    # 后端还连着时拿不到独占锁，压缩失败不影响已清空的结果
    try:
        conn.execute("VACUUM")
    except sqlite3.OperationalError:
        print("提示：数据库文件正在被后端占用，跳过空间压缩（不影响数据已清空）。")
    finally:
        conn.close()

    removed = clear_dir(UPLOAD_DIR)
    removed += clear_dir(KNOWLEDGE_DIR)

    # 重建三个角色账号（init_db 内部有「表为空才插入」的判断，可重复执行）
    from app.store.db import init_db

    init_db()

    conn = sqlite3.connect(DB_PATH, timeout=30)
    after = snapshot(conn, tables)
    conn.close()

    print(f"清理后：{fmt(after)}")
    print(f"已删除文件：{removed} 个（uploads / knowledge）")
    if after.get("users") != 3:
        print("[!] 角色账号不完整，请检查 app/store/db.py 的 init_db。")
        return 1
    print("完成：业务数据已清空，已重建 3 个角色账号与 4 个默认集合。刷新前端页面即可从零走一遍流程。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
