#!/usr/bin/env python3
"""按内容频道实时抓取来源目录中的订阅源/API（带浏览器请求头与域名限速）。

仅用于公开/已授权来源，不绕过登录、验证码或付费墙。默认只做实时预览（不写库）；
加 --ingest 时把抓取结果写入指定 scope 的 Post/Revision/Evidence（历史导入且不触发通知）。

示例：
    .venv/bin/python scripts/live_crawl.py --channel hardtech --allow-catalog-hosts
    .venv/bin/python scripts/live_crawl.py --ids openai-news,arxiv-cs-ai,hf-daily-papers --allow-catalog-hosts
    .venv/bin/python scripts/live_crawl.py --channel ai_dev --limit 8 --allow-catalog-hosts
    FSR_ALLOWED_OUTBOUND_HOSTS=... .venv/bin/python scripts/live_crawl.py --ingest --scope-id company --channel product_business
    .venv/bin/python scripts/live_crawl.py --ids nature --allow-catalog-hosts \
        --headers '{"Referer":"https://www.nature.com/","Accept-Language":"en-US,en;q=0.9"}'
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.config import reset_settings_cache  # noqa: E402
from app.services import collect, source_catalog  # noqa: E402

DOMAIN_MIN_INTERVAL = {
    "export.arxiv.org": 3.5,
    "api.github.com": 1.2,
    "www.nature.com": 1.0,
    "hn.algolia.com": 0.5,
}
_domain_locks: Dict[str, threading.Lock] = {}
_domain_last: Dict[str, float] = {}
_domain_guard = threading.Lock()


def _throttle(url: str) -> None:
    host = urlparse(url).hostname or ""
    interval = DOMAIN_MIN_INTERVAL.get(host)
    if not interval:
        return
    with _domain_guard:
        lock = _domain_locks.setdefault(host, threading.Lock())
    with lock:
        last = _domain_last.get(host, 0.0)
        wait = interval - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        _domain_last[host] = time.time()


def _fetch_raw(item: Dict[str, Any], headers: Dict[str, str] | None, profile: str) -> List[Dict[str, Any]]:
    provider = item["provider"]
    url = item["url"]
    _throttle(url)
    max_bytes = int(item.get("maxBytes") or 2_000_000)
    text = collect.fetch_text(url, headers=headers, profile=profile, max_bytes=max_bytes)
    if provider == "rss":
        return collect.parse_rss(text, url)
    if provider == "json_api":
        return collect.parse_json_api(text)
    if provider == "web_diff":
        return collect.parse_web_diff("", text, url)
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="FSR 实时来源抓取（浏览器请求头/域名限速/仅公开或授权源）")
    parser.add_argument("--channel", action="append", default=None, help="ai_dev / hardtech / product_business / industry，可重复")
    parser.add_argument("--ids", default=None, help="逗号分隔的 catalog id")
    parser.add_argument("--limit", type=int, default=None, help="最多处理多少个来源")
    parser.add_argument("--workers", type=int, default=4, help="并发线程数（1-8）")
    parser.add_argument("--profile", default="rotate", help="请求头配置：rotate / chrome-mac / chrome-win / firefox / safari")
    parser.add_argument("--headers", default=None, help="额外请求头 JSON（不能覆盖 Authorization/Cookie/Host）")
    parser.add_argument("--include-web", action="store_true", help="包含默认关闭的 web_diff 来源（需自行确认条款/授权）")
    parser.add_argument("--allow-catalog-hosts", action="store_true", help="临时将所选目录来源域名加入 FSR_ALLOWED_OUTBOUND_HOSTS")
    parser.add_argument("--ingest", action="store_true", help="把结果写入指定 scope（默认只预览不写库）")
    parser.add_argument("--scope-id", default="company", help="--ingest 的目标 scope（默认 company）")
    parser.add_argument("--sample", type=int, default=3, help="预览时每个来源输出多少条样例")
    args = parser.parse_args()

    extra_headers = json.loads(args.headers) if args.headers else None
    if extra_headers is not None and not isinstance(extra_headers, dict):
        parser.error("--headers must be a JSON object")
    data = source_catalog.load_catalog()
    wanted_ids = {x.strip() for x in (args.ids or "").split(",") if x.strip()}
    selected = []
    hosts = set()
    for item in data["sources"]:
        if wanted_ids and item["id"] not in wanted_ids:
            continue
        if args.channel and item.get("channel") not in args.channel:
            continue
        if not args.include_web and not wanted_ids and not item.get("defaultEnabled", False):
            continue
        if item["provider"] == "web_diff" and not args.include_web and not wanted_ids:
            continue
        selected.append(item)
        hosts.add(urlparse(item["url"]).hostname or "")
        for extra in item.get("extraAllowlistHosts") or []:
            hosts.add(str(extra).lower())
    hosts.discard("")
    if args.limit:
        selected = selected[: args.limit]
    if args.allow_catalog_hosts:
        existing = {h.strip() for h in os.environ.get("FSR_ALLOWED_OUTBOUND_HOSTS", "").split(",") if h.strip()}
        os.environ["FSR_ALLOWED_OUTBOUND_HOSTS"] = ",".join(sorted(existing | hosts))
        reset_settings_cache()
    if not selected:
        print("没有匹配的来源。", file=sys.stderr)
        return 2

    if args.ingest:
        from app.db import SessionLocal
        from app.models import Source
        from sqlalchemy import select

        db = SessionLocal()
        try:
            source_catalog.import_catalog(db, scope_id=args.scope_id, include_web=args.include_web)
            scope_sources = {
                (s.provider, s.normalized_key): s
                for s in db.scalars(select(Source).where(Source.scope_id == args.scope_id)).all()
            }
        finally:
            db.close()

    def crawl(item: Dict[str, Any]) -> Dict[str, Any]:
        started = time.time()
        try:
            if args.ingest:
                raw = _fetch_raw(item, extra_headers, args.profile)
                from app.db import SessionLocal
                from sqlalchemy import select
                from app.models import Source

                db = SessionLocal()
                try:
                    src = db.scalar(
                        select(Source).where(
                            Source.scope_id == args.scope_id,
                            Source.provider == item["provider"],
                            Source.normalized_key == collect.canonical_url(item["url"]),
                        )
                    )
                    if src is None:
                        return {"id": item["id"], "status": "error", "error": "source_not_imported"}
                    items = [collect.normalize_item(row, idx) for idx, row in enumerate(raw)]
                    result = collect.ingest_items(db, source=src, items=items, historical=True, suppress_delivery=True)
                    db.commit()
                    return {
                        "id": item["id"], "channel": item.get("channel"), "provider": item["provider"],
                        "status": "ok", "bytes": None, "items": len(items),
                        "created": result["createdPosts"], "revisions": result["updatedRevisions"],
                        "skipped": result["skipped"], "first": (items[0]["title"][:60] if items else ""),
                        "ms": int((time.time() - started) * 1000),
                    }
                finally:
                    db.close()
            if item["provider"] == "web_diff":
                _throttle(item["url"])
                text = collect.fetch_text(item["url"], headers=extra_headers, profile=args.profile, max_bytes=int(item.get("maxBytes") or 2_000_000))
                return {
                    "id": item["id"], "channel": item.get("channel"), "provider": "web_diff", "status": "ok",
                    "bytes": len(text.encode("utf-8")), "items": None, "ms": int((time.time() - started) * 1000),
                    "first": text[:60].replace("\n", " "),
                }
            _throttle(item["url"])
            result = collect.preview_source(
                item["provider"], item["url"], headers=extra_headers, profile=args.profile,
                max_bytes=int(item.get("maxBytes") or 2_000_000),
            )
            sample = result["sample"][0]["title"] if result.get("sample") else ""
            return {
                "id": item["id"], "channel": item.get("channel"), "provider": item["provider"], "status": "ok",
                "count": result["count"], "first": (sample or "")[:60], "ms": int((time.time() - started) * 1000),
            }
        except Exception as exc:  # noqa: BLE001 - report per-source failures without stopping batch
            return {
                "id": item["id"], "channel": item.get("channel"), "provider": item["provider"], "status": "error",
                "error": f"{type(exc).__name__}: {str(exc)[:180]}", "ms": int((time.time() - started) * 1000),
            }

    workers = max(1, min(8, args.workers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(crawl, selected))
    for row in results:
        if row["status"] == "ok":
            detail = f"items={row.get('items') or row.get('count') or row.get('bytes')}" + (f" first={row.get('first', '')}" if row.get("first") else "")
            print(f"[OK] {row['channel'] or '-':<16} {row['id']:<30} {row['provider']:<9} {detail} ({row['ms']}ms)")
        else:
            print(f"[ERR] {row['channel'] or '-':<16} {row['id']:<30} {row['provider']:<9} {row.get('error')}")
    ok = sum(1 for r in results if r["status"] == "ok")
    print(json.dumps({"total": len(results), "ok": ok, "failed": len(results) - ok, "ingested": bool(args.ingest), "scopeId": args.scope_id if args.ingest else None}, ensure_ascii=False))
    return 0 if ok > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
