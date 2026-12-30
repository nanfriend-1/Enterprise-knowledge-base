#!/usr/bin/env bash
# 一条命令拉起前后端开发环境
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"

if [ ! -d "$ROOT/server/.venv" ]; then
  echo "→ 创建 Python 虚拟环境"
  python3 -m venv "$ROOT/server/.venv"
  "$ROOT/server/.venv/bin/pip" install -q -r "$ROOT/server/requirements.txt"
fi

echo "→ 启动后端 http://127.0.0.1:8001"
cd "$ROOT/server"
"$ROOT/server/.venv/bin/uvicorn" app.main:app --reload --port 8001 &
BACK_PID=$!
trap 'kill $BACK_PID 2>/dev/null || true' EXIT

if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "→ 安装前端依赖"
  (cd "$ROOT/frontend" && npm install)
fi

echo "→ 启动前端 http://localhost:5173"
cd "$ROOT/frontend"
npm run dev
