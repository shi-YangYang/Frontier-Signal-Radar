#!/usr/bin/env bash
# 纯本地开发启动（不启动 Docker）：API（uvicorn --reload）+ Web（next dev）。
# 默认使用 .venv、SQLite（apps/api 默认 ./data/fsr.sqlite3）与本地端口 8000/3000。
# 若 FSR 的 Compose 栈正在运行，会先停止它，确保开发模式只保留本地进程。
# 需要完整栈（Postgres/Redis/Worker/Beat/Nginx）时请改用：
#   make up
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

stop_compose_stack() {
  if ! command -v docker >/dev/null 2>&1; then
    return 0
  fi
  if ! docker ps --filter "label=com.docker.compose.project=fsr" --format '{{.ID}}' 2>/dev/null | grep -q .; then
    return 0
  fi
  echo "==> 检测到 FSR Docker 栈正在运行，先停止（开发模式只启动本地进程）"
  local compose_args=(-f "$ROOT/infra/docker-compose.yml")
  if [[ -f "$ROOT/infra/.env" ]]; then
    compose_args=(--env-file "$ROOT/infra/.env" "${compose_args[@]}")
  fi
  docker compose "${compose_args[@]}" down --remove-orphans
}

stop_compose_stack

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"

port_busy_loopback() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP@"127.0.0.1:${port}" -sTCP:LISTEN >/dev/null 2>&1
  else
    return 1
  fi
}

port_busy_any() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"${port}" -sTCP:LISTEN >/dev/null 2>&1
  else
    return 1
  fi
}

if port_busy_loopback "$API_PORT"; then
  echo "错误: API 端口 ${API_PORT} 已被占用。" >&2
  echo "      如果已有 make dev 在运行，请先停止它；或使用 API_PORT=8001 make dev 换端口重试。" >&2
  exit 1
fi
if port_busy_any "$WEB_PORT"; then
  echo "错误: Web 端口 ${WEB_PORT} 已被占用。" >&2
  echo "      请停止占用该端口的进程，或使用 WEB_PORT=3001 make dev 换端口重试。" >&2
  exit 1
fi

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
poll_pid=""
cleanup() {
  trap - EXIT INT TERM
  [[ -n "$api_pid" ]] && kill "$api_pid" 2>/dev/null || true
  [[ -n "$web_pid" ]] && kill "$web_pid" 2>/dev/null || true
  [[ -n "$poll_pid" ]] && kill "$poll_pid" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "==> 启动 API: http://127.0.0.1:${API_PORT}"
"$PY" -m uvicorn app.main:app --app-dir apps/api --host 127.0.0.1 --port "$API_PORT" --reload &
api_pid=$!

api_ready=0
for _ in $(seq 1 90); do
  if ! kill -0 "$api_pid" 2>/dev/null; then
    api_status=0
    wait "$api_pid" 2>/dev/null || api_status=$?
    echo "错误: API 进程启动失败（退出码 ${api_status}）。请检查上方日志。" >&2
    exit 1
  fi
  if "$PY" -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:${API_PORT}/health', timeout=1).status == 200 else 1)" 2>/dev/null; then
    api_ready=1
    break
  fi
  sleep 0.5
done
if [[ "$api_ready" -ne 1 ]]; then
  echo "错误: API 在 45 秒内未就绪（http://127.0.0.1:${API_PORT}/health）。请检查上方日志与端口设置。" >&2
  exit 1
fi

echo "==> 启动 Web: http://127.0.0.1:${WEB_PORT} （代理到 ${FSR_API_BASE_URL:-http://127.0.0.1:${API_PORT}}）"
FSR_API_BASE_URL="${FSR_API_BASE_URL:-http://127.0.0.1:${API_PORT}}" PORT="$WEB_PORT" \
  npm --prefix apps/web run dev &
web_pid=$!

if [[ "${FSR_DEV_POLL:-1}" != "0" ]]; then
  echo "==> 启动本地轮询器（每 ${FSR_DEV_POLL_SECONDS:-30} 秒批量轮询来源；FSR_DEV_POLL=0 可关闭）"
  "$PY" scripts/dev_poller.py &
  poll_pid=$!
else
  echo "提示: 已关闭本地轮询器（FSR_DEV_POLL=0）"
fi

echo "按 Ctrl+C 同时停止 API、Web 与本地轮询器。"
while true; do
  if ! kill -0 "$api_pid" 2>/dev/null; then
    api_status=0
    wait "$api_pid" 2>/dev/null || api_status=$?
    echo "错误: API 进程已退出（退出码 ${api_status}）。请检查上方日志；Web 已同步停止。" >&2
    exit 1
  fi
  if ! kill -0 "$web_pid" 2>/dev/null; then
    web_status=0
    wait "$web_pid" 2>/dev/null || web_status=$?
    echo "错误: Web 进程已退出（退出码 ${web_status}）。请检查上方日志；API 已同步停止。" >&2
    exit 1
  fi
  if [[ -n "$poll_pid" ]] && ! kill -0 "$poll_pid" 2>/dev/null; then
    poll_status=0
    wait "$poll_pid" 2>/dev/null || poll_status=$?
    echo "错误: 本地轮询器已退出（退出码 ${poll_status}）。请检查上方日志；API/Web 已同步停止。" >&2
    exit 1
  fi
  sleep 1
done
