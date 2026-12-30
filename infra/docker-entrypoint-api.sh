#!/bin/sh
# API 容器入口：先执行 Alembic 迁移，再启动 Uvicorn。
# 数据库由 Compose 健康检查保证可用；短暂失败时重试，最终失败则退出让编排器重启。
set -eu

cd /app

attempt=1
until alembic upgrade head; do
    if [ "$attempt" -ge 10 ]; then
        echo "fsr-entrypoint: alembic upgrade head failed after ${attempt} attempts" >&2
        exit 1
    fi
    echo "fsr-entrypoint: migration not ready (attempt ${attempt}/10), retrying in 3s" >&2
    attempt=$((attempt + 1))
    sleep 3
done

# 仅在受信反代（Nginx）后信任转发头；API 端口不直接暴露到宿主机。
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --proxy-headers \
    --forwarded-allow-ips="${FSR_FORWARDED_ALLOW_IPS:-*}"
