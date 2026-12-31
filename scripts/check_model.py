#!/usr/bin/env python3
"""检查真实模型网关解析与连通性（绝不输出密钥值）。

用法：
    .venv/bin/python scripts/check_model.py            # 打印有效配置（脱敏）
    .venv/bin/python scripts/check_model.py --live     # 发起一次最小真实调用

凭据引用支持 env:NAME、dsh:NAME（默认读取 ~/.dsh/.credentials.yaml 的 refs 映射）、file:/path。
本地开发可使用 FSR_MODEL_API_KEY_REF=dsh:OPENCODE_GO_API_KEY；部署环境请用 env:/密钥管理注入。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for candidate in (API_DIR, ROOT):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from app.config import get_settings, reset_settings_cache  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.services import model_gateway  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 FSR 模型网关配置")
    parser.add_argument("--live", action="store_true", help="向模型网关发送一次最小真实请求")
    args = parser.parse_args()
    reset_settings_cache()
    db = SessionLocal()
    try:
        config = model_gateway.resolve_model_config(db)
    finally:
        db.close()
    summary = {
        "enabled": config["enabled"],
        "provider": config["provider"],
        "model": config["model"],
        "baseUrl": config["base_url"],
        "source": config["source"],
        "apiKeyRef": config["api_key_ref"],
        "reason": config["reason"],
        "timeoutSeconds": config["timeout_seconds"],
        "maxRetries": config["max_retries"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not args.live:
        return 0 if config["enabled"] else 2
    if not config["enabled"]:
        print("模型网关未启用或凭据不可用，未发起请求。", file=sys.stderr)
        return 2
    try:
        result = model_gateway.chat_completion(
            config,
            [{"role": "user", "content": "只回复 OK"}],
            temperature=0.0,
            max_tokens=64,
        )
    except model_gateway.ModelGatewayError as exc:
        print(f"模型调用失败：{exc.code} {exc.message}", file=sys.stderr)
        return 1
    print(json.dumps({
        "ok": True,
        "model": result["model"],
        "provider": result["provider"],
        "latencyMs": result["latency_ms"],
        "usage": result["usage"],
        "contentPreview": (result["content"] or "")[:80],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
