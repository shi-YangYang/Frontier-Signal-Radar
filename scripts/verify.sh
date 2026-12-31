#!/usr/bin/env bash
# 本地/CI 统一验证：后端 pytest、前端 typecheck + build、Worker 语法、脚本语法与 Compose 配置。
# 可选跳过：SKIP_API=1 / SKIP_WEB=1 / SKIP_WORKERS=1 / SKIP_COMPOSE=1
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
else
  PY="python3"
fi

failures=0
step() {
  local label="$1"
  shift
  echo ""
  echo "==> ${label}"
  if "$@"; then
    echo "-- OK: ${label}"
  else
    echo "-- FAILED: ${label}" >&2
    failures=$((failures + 1))
  fi
}

if [[ "${SKIP_API:-0}" != "1" ]]; then
  if [[ -d "tests/api" ]]; then
    step "API pytest (tests/api)" "$PY" -m pytest tests/api -q
  else
    echo "-- FAILED: tests/api 目录不存在" >&2
    failures=$((failures + 1))
  fi
fi

if [[ "${SKIP_WEB:-0}" != "1" ]]; then
  if [[ ! -d "apps/web/node_modules" ]]; then
    echo "-- FAILED: apps/web/node_modules 不存在，请先运行 npm ci --prefix apps/web" >&2
    failures=$((failures + 1))
  else
    step "Web typecheck" npm --prefix apps/web run typecheck
    step "Web build" npm --prefix apps/web run build
  fi
fi

if [[ "${SKIP_WORKERS:-0}" != "1" ]]; then
  if compgen -G "workers/*.py" > /dev/null; then
    step "Workers py_compile" "$PY" -m py_compile workers/*.py
  else
    echo "-- FAILED: workers/*.py 不存在" >&2
    failures=$((failures + 1))
  fi
  step "Shell syntax (scripts + infra)" bash -n scripts/verify.sh scripts/dev-up.sh scripts/stack.sh
  if [[ -f "infra/docker-entrypoint-api.sh" ]]; then
    if ! bash -n infra/docker-entrypoint-api.sh; then
      echo "-- FAILED: bash -n infra/docker-entrypoint-api.sh" >&2
      failures=$((failures + 1))
    fi
  fi
fi

if [[ "${SKIP_COMPOSE:-0}" != "1" ]] && command -v docker > /dev/null 2>&1; then
  if [[ -f "infra/docker-compose.yml" && -f "infra/.env.example" ]]; then
    step "Compose config" docker compose -f infra/docker-compose.yml --env-file infra/.env.example config -q
    if [[ -f "infra/docker-compose.dev.yml" ]]; then
      step "Compose dev config" docker compose -f infra/docker-compose.yml -f infra/docker-compose.dev.yml --env-file infra/.env.example config -q
    fi
  fi
fi

echo ""
if [[ "$failures" -eq 0 ]]; then
  echo "verify: ALL CHECKS PASSED"
  exit 0
fi
echo "verify: ${failures} CHECK(S) FAILED" >&2
exit 1
