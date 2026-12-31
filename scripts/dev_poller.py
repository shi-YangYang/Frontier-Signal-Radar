#!/usr/bin/env python3
"""本地开发轮询器：不依赖 Redis/Celery，按来源间隔顺序轮询启用来源并打印结果。"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for candidate in (str(ROOT), str(API_DIR)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from app.config import get_settings, reset_settings_cache  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Scope  # noqa: E402
from app.services.polling import poll_sources_sync  # noqa: E402
from app.services.source_catalog import ensure_default_catalog  # noqa: E402

_stopping = False


def _request_stop(signum, frame):  # noqa: ARG001
    global _stopping
    _stopping = True


def _company_scope_id() -> str | None:
    db = SessionLocal()
    try:
        scope = db.get(Scope, "company")
        if scope is None:
            scope = db.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))
        return scope.id if scope is not None else None
    finally:
        db.close()


def _sleep(seconds: float) -> None:
    waited = 0.0
    while waited < seconds and not _stopping:
        chunk = min(1.0, seconds - waited)
        time.sleep(chunk)
        waited += chunk


def main() -> int:
    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    reset_settings_cache()
    settings = get_settings()
    interval = max(5, int(os.getenv("FSR_DEV_POLL_SECONDS", "30")))
    batch = max(1, min(int(os.getenv("FSR_DEV_POLL_BATCH", "3")), 20))

    try:
        result = ensure_default_catalog() if settings.auto_import_catalog else None
        if result and result.get("imported"):
            print(f"[poll] 来源目录已初始化：新增 {result['imported']} 个来源", flush=True)
    except Exception as exc:  # keep the poller alive for later retries
        print(f"[poll] 来源目录初始化失败：{type(exc).__name__}: {str(exc)[:200]}", flush=True)

    print(
        f"==> 本地轮询器已启动（环境 {settings.env}；每 {interval} 秒，每批最多 {batch} 个来源）",
        flush=True,
    )
    idle_logged = False
    while not _stopping:
        try:
            scope_id = _company_scope_id()
            if scope_id is None:
                if not idle_logged:
                    print("[poll] 尚未初始化组织范围；等待管理员创建或种子数据…", flush=True)
                    idle_logged = True
            else:
                idle_logged = False
                summary = poll_sources_sync(
                    scope_id=scope_id,
                    limit=batch,
                    respect_interval=True,
                    force=False,
                )
                results = summary.get("results") or []
                if not results:
                    print(f"[poll {time.strftime('%H:%M:%S')}] 暂无到期来源", flush=True)
                for item in results:
                    line = (
                        f"[poll {time.strftime('%H:%M:%S')}] {item.get('sourceName')} | {item.get('status')} | "
                        f"抓取 {item.get('fetched', 0)} | 新增 {item.get('createdPosts', 0)} | "
                        f"质量拒绝 {item.get('rejectedByQuality', 0)}"
                    )
                    if item.get("error"):
                        line += f" | {str(item['error'])[:160]}"
                    print(line, flush=True)
        except Exception as exc:
            print(f"[poll] 本轮轮询异常：{type(exc).__name__}: {str(exc)[:200]}", flush=True)
        _sleep(interval)
    print("==> 本地轮询器已停止", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
