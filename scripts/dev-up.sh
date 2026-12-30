#!/usr/bin/env bash
# 纯本地开发启动（不使用 Docker）：API（uvicorn --reload）+ Web（next dev）。
# 默认使用 .venv、SQLite（apps/api 默认 ./data/fsr.sqlite3）与本地端口 8000/3000。
# 需要完整栈（Postgres/Redis/Worker/Beat/Nginx）请使用：
#   cp infra/.env.example infra/.env && docker compose -f infra/docker-compose.yml up -d --build
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  echo "未找到虚拟环境解释器 ${PY}。请先：" >&2
  echo "  python3 -m venv .venv && .venv/bin/pip install -r apps/api/requirements.txt" >&2
  exit 1
fi
if [[ ! -d "apps/web/node_modules" ]]; then
  echo "未找到 apps/web/node_modules。请先：npm ci --prefix apps/web" >&2
  exit 1
fi

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"

# 若仓库根有 .env，后端 pydantic-settings 会自动读取；否则使用内置默认值。
if [[ -f "apps/api/alembic.ini" ]]; then
  echo "==> 执行数据库迁移（alembic upgrade head）"
  if ! "$PY" -m alembic -c apps/api/alembic.ini upgrade head; then
    echo "数据库迁移失败，请检查 FSR_DATABASE_URL 与 Alembic 配置。" >&2
    exit 1
  fi
else
  echo "提示：未找到 apps/api/alembic.ini，跳过迁移（请确认后端已完成初始化）。" >&2
fi

api_pid=""
web_pid=""
cleanup() {
  trap - EXIT INT TERM
  [[ -n "$api_pid" ]] && kill "$api_pid" 2>/dev/null || true
  [[ -n "$web_pid" ]] && kill "$web_pid" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> 启动 API: http://127.0.0.1:${API_PORT}"
"$PY" -m uvicorn app.main:app --app-dir apps/api --host 127.0.0.1 --port "$API_PORT" --reload &
api_pid=$!

echo "==> 启动 Web: http://127.0.0.1:${WEB_PORT} （代理到 ${FSR_API_BASE_URL:-http://127.0.0.1:${API_PORT}}）"
FSR_API_BASE_URL="${FSR_API_BASE_URL:-http://127.0.0.1:${API_PORT}}" PORT="$WEB_PORT" \
  npm --prefix apps/web run dev &
web_pid=$!

echo "按 Ctrl+C 同时停止 API 与 Web。"
wait
