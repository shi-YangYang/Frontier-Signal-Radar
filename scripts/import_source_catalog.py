#!/usr/bin/env python3
"""将 packages/sources/catalog.json 导入指定范围的来源表（幂等，不抓取网络）。

示例：
    .venv/bin/python scripts/import_source_catalog.py --scope-id company --dry-run
    .venv/bin/python scripts/import_source_catalog.py --scope-id company
    .venv/bin/python scripts/import_source_catalog.py --scope-id company --include-web --ids anthropic-news
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.config import reset_settings_cache  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.services.source_catalog import import_catalog, load_catalog  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 FSR 精选消息源目录（不触发抓取）")
    parser.add_argument("--scope-id", help="目标范围 ID（例如 company 或 team-product）")
    parser.add_argument("--include-web", action="store_true", help="同时导入需要条款确认的 web_diff 来源（默认不导入）")
    parser.add_argument("--ids", nargs="*", default=None, help="仅导入指定 catalog id")
    parser.add_argument("--channel", action="append", default=None, help="仅导入指定频道（ai_dev/hardtech/product_business/industry，可重复）")
    parser.add_argument("--dry-run", action="store_true", help="只报告将导入的数量，不写库")
    parser.add_argument("--schedule", type=int, default=None, help="覆盖所有来源的抓取间隔（秒）")
    parser.add_argument("--rights", choices=["link_only", "excerpt", "licensed_full"], default=None)
    parser.add_argument("--list", action="store_true", help="仅列出目录，不连数据库")
    args = parser.parse_args()
    if args.list:
        data = load_catalog()
        for item in data["sources"]:
            flag = "默认精选" if item.get("defaultEnabled") else "需显式启用"
            print(f"{item['id']:<30} {item.get('channel','-'):<16} {item.get('subcategory','-'):<14} {item.get('qualityTier','-'):<13} {flag} {item['provider']:<8} {item['rights']:<12} {item['url']}")
        return 0
    if not args.scope_id:
        parser.error("--scope-id is required unless --list is used")
    reset_settings_cache()
    db = SessionLocal()
    try:
        result = import_catalog(
            db,
            scope_id=args.scope_id,
            include_web=args.include_web,
            source_ids=args.ids,
            channels=args.channel,
            dry_run=args.dry_run,
            schedule_override=args.schedule,
            rights_override=args.rights,
        )
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["imported"]:
        print("\n启用真实抓取前，请在部署环境设置 FSR_ALLOWED_OUTBOUND_HOSTS（仅列出获批域名），例如：")
        print("FSR_ALLOWED_OUTBOUND_HOSTS=" + ",".join(result["allowlistHosts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
