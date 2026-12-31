#!/usr/bin/env bash
# 统一 FSR Compose 栈入口（通常由 Makefile 调用）：
#   make up / make admin / make demo / make logs / make ps / make down / make config
# 仍可使用完整 Compose 命令，但请显式传入 --env-file infra/.env。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE="${FSR_ENV_FILE:-$ROOT/infra/.env}"
ENV_EXAMPLE="${FSR_ENV_EXAMPLE:-$ROOT/infra/.env.example}"
COMPOSE_FILE="$ROOT/infra/docker-compose.yml"

usage() {
  cat <<'EOF'
用法: bash scripts/stack.sh <命令> [参数]

  env               仅创建并校验 infra/.env（首次自动随机化本地密钥）
  up                构建并启动完整 Compose 栈（首次自动创建 infra/.env）
  ps                查看服务状态
  logs [服务...]     跟随日志；默认 api worker beat
  admin [邮箱]       创建首个管理员（交互输入密码）
  demo              写入虚构演示数据（仅本地/演示环境）
  down              停止并移除容器，保留数据卷
  config            用 infra/.env.example 校验 Compose 配置
  help              显示本帮助
EOF
}

die() {
  echo "错误: $*" >&2
  exit 1
}

need_docker() {
  command -v docker >/dev/null 2>&1 || die "未找到 docker，请先安装 Docker Engine 24+。"
  docker compose version >/dev/null 2>&1 || die "未找到 Docker Compose v2，请确认 docker compose 可用。"
}

random_hex() {
  local bytes="${1:-24}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$bytes"
  else
    od -An -N "$bytes" -tx1 /dev/urandom | tr -d ' \n'
  fi
}

set_env_value() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
  awk -v key="$key" -v value="$value" '
    BEGIN { FS = OFS = "=" }
    $1 == key && !done { print key "=" value; done = 1; next }
    { print }
  ' "$ENV_FILE" > "$tmp"
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE" 2>/dev/null || true
}

ensure_env() {
  if [[ ! -f "$ENV_FILE" ]]; then
    [[ -f "$ENV_EXAMPLE" ]] || die "未找到环境模板 ${ENV_EXAMPLE}。"
    mkdir -p "$(dirname "$ENV_FILE")"
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    chmod 600 "$ENV_FILE" 2>/dev/null || true
    set_env_value FSR_SECRET_KEY "$(random_hex 32)"
    set_env_value POSTGRES_PASSWORD "$(random_hex 24)"
    echo "==> 已创建 ${ENV_FILE}：已随机生成 FSR_SECRET_KEY 与 POSTGRES_PASSWORD。"
    echo "    该文件不会入库；端口、模型或其他集成可在其中调整。"
  fi

  local invalid=0
  if grep -Eq '^FSR_SECRET_KEY=(change-me-in-production)?$' "$ENV_FILE"; then
    echo "错误: $ENV_FILE 中的 FSR_SECRET_KEY 仍是占位值，请先生成强随机密钥。" >&2
    invalid=1
  fi
  if grep -Eq '^POSTGRES_PASSWORD=(change-me-db-password|fsr_local_password)?$' "$ENV_FILE"; then
    echo "错误: $ENV_FILE 中的 POSTGRES_PASSWORD 仍是占位值或为空，请先修改。" >&2
    invalid=1
  fi
  if [[ "$invalid" -ne 0 ]]; then
    die "请编辑 $ENV_FILE 后重试（可用 openssl rand -hex 32 生成密钥）。"
  fi
}

compose() {
  local env_file="$1"
  shift
  docker compose --env-file "$env_file" -f "$COMPOSE_FILE" "$@"
}

http_port() {
  local port
  port="$(awk -F= '$1 == "FSR_HTTP_PORT" { print $2; exit }' "$ENV_FILE" 2>/dev/null || true)"
  echo "${port:-8080}"
}

cmd="${1:-help}"
if [[ $# -gt 0 ]]; then shift; fi

case "$cmd" in
  help|-h|--help)
    usage
    ;;
  env)
    ensure_env
    echo "==> $ENV_FILE 已就绪。"
    ;;
  config)
    need_docker
    [[ -f "$ENV_EXAMPLE" ]] || die "未找到环境模板 ${ENV_EXAMPLE}。"
    compose "$ENV_EXAMPLE" config -q
    echo "==> Compose 配置有效（基于 ${ENV_EXAMPLE}）。"
    ;;
  up)
    need_docker
    ensure_env
    compose "$ENV_FILE" up -d --build
    compose "$ENV_FILE" ps
    echo "==> 容器已启动，健康检查通常需要数秒。入口: http://localhost:$(http_port)"
    echo "    首次使用请运行: make admin"
    ;;
  ps)
    need_docker
    ensure_env
    compose "$ENV_FILE" ps
    ;;
  logs)
    need_docker
    ensure_env
    if [[ $# -gt 0 ]]; then
      compose "$ENV_FILE" logs -f "$@"
    else
      compose "$ENV_FILE" logs -f api worker beat
    fi
    ;;
  admin)
    need_docker
    ensure_env
    email="${1:-${ADMIN_EMAIL:-}}"
    if [[ -n "$email" ]]; then
      compose "$ENV_FILE" exec api python scripts/create_admin.py --email "$email"
    else
      compose "$ENV_FILE" exec api python scripts/create_admin.py
    fi
    ;;
  demo)
    need_docker
    ensure_env
    compose "$ENV_FILE" exec -e FSR_DEMO_DATA=1 api python scripts/seed_demo.py
    ;;
  down)
    need_docker
    ensure_env
    compose "$ENV_FILE" down
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
