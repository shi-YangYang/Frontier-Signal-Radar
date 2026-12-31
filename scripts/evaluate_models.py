#!/usr/bin/env python3
"""AC-53 固定样本模型评测与切换门禁 CLI。

示例：
    .venv/bin/python scripts/evaluate_models.py --json
    .venv/bin/python scripts/evaluate_models.py \\
        --model-id mdl_a --model-id mdl_b \\
        --prompt-template strict-v1,strict-v2 --threshold 0.8 --json
    .venv/bin/python scripts/evaluate_models.py --activate --json

不传 --database-url 时使用应用配置（FSR_DATABASE_URL / .env）。JSON 输出仅含
结构化评测结果，不包含凭据引用、密钥、完整提示词或完整模型输出。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for candidate in (API_DIR, ROOT):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="用固定脱敏标注样本评测 FSR 候选模型/提示模板，并按门禁切换默认模型"
    )
    parser.add_argument(
        "--model-id", action="append", dest="model_ids", default=None,
        help="候选 admin 模型 ID，可重复；不传则使用当前默认候选",
    )
    parser.add_argument(
        "--prompt-template", action="append", dest="prompt_templates", default=None,
        help="提示模板，可重复或逗号分隔；默认 strict-v1,strict-v2",
    )
    parser.add_argument("--threshold", type=float, default=0.8, help="通过阈值（0..1，默认 0.8）")
    parser.add_argument("--activate", action="store_true", help="仅在所有候选对比后激活最高分的通过候选")
    parser.add_argument(
        "--case-ids", action="append", dest="case_ids", default=None,
        help="仅评测指定样本 ID，可重复或逗号分隔",
    )
    parser.add_argument(
        "--database-url", default=None,
        help="覆盖 FSR_DATABASE_URL；不传则使用应用配置",
    )
    parser.add_argument("--json", action="store_true", dest="json_output", help="输出结构化 JSON")
    return parser


def parse_list(values: Optional[List[str]], default: Optional[List[str]] = None) -> Optional[List[str]]:
    if values is None:
        return list(default) if default is not None else None
    if isinstance(values, str):
        values = [values]
    result: List[str] = []
    for value in values:
        for part in str(value).split(","):
            part = part.strip()
            if part and part not in result:
                result.append(part)
    return result


def _eligible(item: Dict[str, Any], threshold: float) -> bool:
    return (
        item.get("passed") is True
        and item.get("safetyFailures", 0) == 0
        and float(item.get("score", 0.0)) >= threshold
    )


def execute(
    args: argparse.Namespace,
    db: Any,
    evaluate_fn: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Evaluate every candidate × template, then activate only the best passing one."""
    model_ids = parse_list(args.model_ids)
    templates = parse_list(args.prompt_templates, default=["strict-v1", "strict-v2"])
    case_ids = parse_list(args.case_ids)
    candidates: List[Optional[str]] = list(model_ids) if model_ids else [None]
    results: List[Dict[str, Any]] = []
    for model_id in candidates:
        for template in templates or []:
            results.append(
                evaluate_fn(
                    db,
                    model_id=model_id,
                    prompt_template=template,
                    threshold=args.threshold,
                    activate=False,
                    case_ids=case_ids,
                )
            )

    activation: Optional[Dict[str, Any]] = None
    if args.activate:
        eligible = [item for item in results if _eligible(item, args.threshold)]
        if eligible:
            best = eligible[0]
            for item in eligible[1:]:
                if float(item.get("score", 0.0)) > float(best.get("score", 0.0)):
                    best = item
            # Re-run the winner with activate=True so the gate is enforced again
            # and only the single highest-scoring passing candidate can switch.
            activation = evaluate_fn(
                db,
                model_id=best.get("modelId"),
                prompt_template=best.get("promptTemplate"),
                threshold=args.threshold,
                activate=True,
                case_ids=case_ids,
            )
    return {"results": results, "activation": activation}


def _print_summary(output: Dict[str, Any], *, activate_requested: bool) -> None:
    for result in output.get("results", []):
        status = "PASS" if result.get("passed") else "FAIL"
        line = (
            f"{result.get('runId')} model={result.get('modelId')} "
            f"template={result.get('promptTemplate')} score={result.get('score')} "
            f"{status} safetyFailures={result.get('safetyFailures')}"
        )
        if result.get("reason"):
            line += f" reason={result.get('reason')}"
        print(line)
        for case in result.get("cases") or []:
            if not case.get("passed"):
                failures = ",".join(str(code) for code in (case.get("failures") or []))
                print(f"  - {case.get('caseId')}: {failures}")
    if activate_requested:
        activation = output.get("activation")
        if activation:
            print(
                f"activation: runId={activation.get('runId')} model={activation.get('modelId')} "
                f"template={activation.get('promptTemplate')} activated={activation.get('activated')} "
                f"defaultId={activation.get('defaultId')} "
                f"defaultPromptTemplate={activation.get('defaultPromptTemplate')} "
                f"reason={activation.get('reason')}"
            )
        else:
            print("activation: 无通过门禁的候选，未切换默认模型。")


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 0.0 <= args.threshold <= 1.0:
        parser.error("--threshold 必须在 0 到 1 之间")
    templates = parse_list(args.prompt_templates, default=["strict-v1", "strict-v2"])
    if not templates:
        parser.error("--prompt-template 不能为空")
    case_ids = parse_list(args.case_ids)
    if args.case_ids is not None and not case_ids:
        parser.error("--case-ids 不能为空")

    if args.database_url:
        os.environ["FSR_DATABASE_URL"] = args.database_url

    try:
        from app.config import reset_settings_cache

        reset_settings_cache()
        from app import db as db_module

        if args.database_url:
            db_module.reset_engine(args.database_url)
        from app.services.model_eval import ModelEvalError, evaluate_model

        db = db_module.SessionLocal()
        try:
            output = execute(args, db, evaluate_model)
        finally:
            db.close()
    except ModelEvalError as exc:
        error = {
            "code": exc.code,
            "message": exc.message,
            "statusCode": exc.status_code,
            "retryable": exc.retryable,
        }
        if args.json_output:
            print(json.dumps({"error": error}, ensure_ascii=False))
        else:
            print(f"模型评测失败：{exc.code} {exc.message}", file=sys.stderr)
        return 2

    if args.json_output:
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        _print_summary(output, activate_requested=args.activate)

    if args.activate:
        activation = output.get("activation")
        return 0 if activation and activation.get("activated") is True else 1
    return 0 if all(item.get("passed") is True for item in output.get("results", [])) else 1


if __name__ == "__main__":
    raise SystemExit(main())
