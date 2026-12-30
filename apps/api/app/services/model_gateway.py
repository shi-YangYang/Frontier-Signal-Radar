"""Real OpenAI-compatible model gateway with credential references and safe degradation.

Supported credential references:
- ``env:NAME``  environment variable
- ``dsh:NAME``  local DSH credential store ``~/.dsh/.credentials.yaml`` (refs mapping)
- ``file:/abs/path``  a file containing the secret (trimmed)

Secrets are resolved at call time and never included in logs, errors, audits or API payloads.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..config import get_settings
from ..models import AppSetting


class ModelGatewayError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.status_code = status_code


_DSH_REFS_CACHE: Optional[Tuple[float, Dict[str, str]]] = None


def _parse_dsh_refs(path: Path) -> Dict[str, str]:
    """Read the ``refs:`` mapping from the DSH credentials file without extra dependencies."""
    text = path.read_text(encoding="utf-8")
    refs: Dict[str, str] = {}
    in_refs = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^refs:\s*$", line):
            in_refs = True
            continue
        if in_refs and re.match(r"^[^\s]", line):
            break
        if in_refs:
            match = re.match(r"^\s+([A-Za-z0-9_.-]+):\s*(.*?)\s*$", line)
            if match:
                value = match.group(2).strip().strip('"').strip("'")
                if value:
                    refs[match.group(1)] = value
    return refs


def _dsh_refs(path: Path) -> Dict[str, str]:
    global _DSH_REFS_CACHE
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _DSH_REFS_CACHE is not None and _DSH_REFS_CACHE[0] == mtime:
        return _DSH_REFS_CACHE[1]
    refs = _parse_dsh_refs(path)
    _DSH_REFS_CACHE = (mtime, refs)
    return refs


def resolve_credential_ref(ref: Optional[str]) -> str:
    """Resolve a credential reference. Never echo the resolved value in errors."""
    if not ref or not str(ref).strip():
        raise ModelGatewayError("MODEL_KEY_REF_MISSING", "未配置模型凭据引用。")
    value_ref = str(ref).strip()
    if value_ref.startswith("env:"):
        name = value_ref[4:].strip()
        secret = os.environ.get(name)
        if not secret:
            raise ModelGatewayError("MODEL_KEY_UNAVAILABLE", f"环境变量 {name} 未设置。")
        return secret
    if value_ref.startswith("dsh:"):
        name = value_ref[4:].strip()
        override = os.environ.get("FSR_DSH_CREDENTIALS_FILE")
        path = Path(override).expanduser() if override else Path.home() / ".dsh" / ".credentials.yaml"
        secret = _dsh_refs(path).get(name)
        if not secret:
            raise ModelGatewayError("MODEL_KEY_UNAVAILABLE", f"本地凭据库中未找到 {name}。")
        return secret
    if value_ref.startswith("file:"):
        path = Path(value_ref[5:]).expanduser()
        try:
            secret = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ModelGatewayError("MODEL_KEY_UNAVAILABLE", "凭据文件不可读取。") from exc
        if not secret:
            raise ModelGatewayError("MODEL_KEY_UNAVAILABLE", "凭据文件为空。")
        return secret
    # Bare value is treated as an environment variable name (safer than a secret literal).
    secret = os.environ.get(value_ref)
    if secret:
        return secret
    raise ModelGatewayError("MODEL_KEY_UNAVAILABLE", "无法解析模型凭据引用，请使用 env:/dsh:/file: 前缀。")


def credential_available(ref: Optional[str]) -> bool:
    try:
        resolve_credential_ref(ref)
        return True
    except ModelGatewayError:
        return False


def _configured_admin_model(db: DBSession) -> Optional[Dict[str, Any]]:
    try:
        setting = db.scalar(select(AppSetting).where(AppSetting.key == "models"))
    except Exception:
        # A fresh local database may not be migrated yet; fall back to environment config.
        db.rollback()
        return None
    if setting is None or not isinstance(setting.value, dict):
        return None
    items = [i for i in (setting.value.get("items") or []) if isinstance(i, dict) and i.get("enabled", True)]
    if not items:
        return None
    default_id = setting.value.get("defaultId")
    return next((i for i in items if i.get("id") == default_id), items[0])


def resolve_model_config(db: DBSession) -> Dict[str, Any]:
    """Resolve effective provider config. Deployment switch is the safety gate.

    When ``FSR_MODEL_ENABLED`` is true, a default enabled admin model overrides the
    deployment provider/model/base URL/credential reference; otherwise environment values
    are used. When the switch is off the runtime is always offline-rules.
    """
    settings = get_settings()
    admin_item = _configured_admin_model(db)
    enabled = bool(settings.model_enabled)
    provider = (admin_item or {}).get("provider") or settings.model_provider or "openai-compatible"
    base_url = ((admin_item or {}).get("baseUrl") or settings.model_base_url or "").strip()
    model_name = ((admin_item or {}).get("modelName") or settings.model_name or "").strip()
    api_key_ref = ((admin_item or {}).get("apiKeyRef") or settings.model_api_key_ref or "").strip()
    source = "admin_model" if admin_item is not None and settings.model_enabled else "environment"
    missing = []
    if not base_url:
        missing.append("base_url")
    if not model_name or model_name == "offline-rules":
        missing.append("model_name")
    if not api_key_ref:
        missing.append("api_key_ref")
    key_available = credential_available(api_key_ref) if api_key_ref else False
    if not enabled:
        reason = "外部模型执行器未启用（FSR_MODEL_ENABLED=false），使用离线规则检索与摘要。"
    elif missing:
        reason = "模型配置不完整（缺少 " + ", ".join(missing) + "），使用离线规则检索与摘要。"
    elif not key_available:
        reason = "模型凭据引用不可用，使用离线规则检索与摘要。"
    else:
        reason = None
    active = enabled and not missing and key_available
    return {
        "enabled": active,
        "provider": provider,
        "base_url": base_url.rstrip("/") if base_url else "",
        "model": model_name or "offline-rules",
        "api_key_ref": api_key_ref,
        "source": source,
        "reason": reason,
        "timeout_seconds": float(os.environ.get("FSR_MODEL_TIMEOUT_SECONDS", "30") or 30),
        "max_retries": int(os.environ.get("FSR_MODEL_MAX_RETRIES", "2") or 2),
        "input_price_per_1k": float(os.environ.get("FSR_MODEL_INPUT_PRICE_PER_1K", "0") or 0),
        "output_price_per_1k": float(os.environ.get("FSR_MODEL_OUTPUT_PRICE_PER_1K", "0") or 0),
    }


def _completion_url(base_url: str) -> str:
    url = base_url.rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def _auth_headers(provider: str, secret: str, session_id: Optional[str]) -> Dict[str, str]:
    headers = {
        "Authorization": f"Bearer {secret}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if provider.strip().lower() == "opencode-go":
        # OpenCode Go requires a per-conversation routing header.
        headers["User-Agent"] = "opencode/1.0"
        headers["x-opencode-session"] = session_id or str(uuid.uuid4())
    else:
        headers["User-Agent"] = "Frontier-Signal-Radar/0.1"
    return headers


def _sanitize_error(message: str, secret: str) -> str:
    text = message.replace(secret, "[redacted]") if secret else message
    return text[:400]


def _post_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    """Single HTTP attempt; kept small and replaceable in unit tests."""
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        response = client.post(url, headers=headers, json=payload)
    return {"status_code": response.status_code, "text": response.text}


def _extract_message_content(data: Dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelGatewayError("MODEL_EMPTY_RESPONSE", "模型未返回 choices。")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        raise ModelGatewayError("MODEL_EMPTY_RESPONSE", "模型响应缺少 message。")
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        raise ModelGatewayError("MODEL_EMPTY_RESPONSE", "模型返回空内容。")
    return content


def _usage_cost(data: Dict[str, Any], usage: Dict[str, Any], config: Dict[str, Any]) -> float:
    for candidate in (
        usage.get("cost"),
        (usage.get("opencode") or {}).get("list_cost") if isinstance(usage.get("opencode"), dict) else None,
    ):
        if isinstance(candidate, (int, float)) and candidate > 0:
            return float(candidate)
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    return (prompt / 1000.0) * float(config.get("input_price_per_1k") or 0) + (
        completion / 1000.0
    ) * float(config.get("output_price_per_1k") or 0)


def chat_completion(
    config: Dict[str, Any],
    messages: List[Dict[str, str]],
    *,
    session_id: Optional[str] = None,
    temperature: float = 0.1,
    max_tokens: int = 1800,
) -> Dict[str, Any]:
    """Call an OpenAI-compatible chat completions endpoint with bounded retries."""
    if not config.get("enabled"):
        raise ModelGatewayError("MODEL_DISABLED", config.get("reason") or "模型未启用。")
    try:
        secret = resolve_credential_ref(config.get("api_key_ref"))
    except ModelGatewayError:
        raise
    provider = str(config.get("provider") or "openai-compatible")
    url = _completion_url(str(config.get("base_url") or ""))
    headers = _auth_headers(provider, secret, session_id)
    payload = {
        "model": config.get("model"),
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    timeout = float(config.get("timeout_seconds") or 30)
    max_retries = max(0, int(config.get("max_retries") or 0))
    started = time.time()
    last_error: Optional[ModelGatewayError] = None
    for attempt in range(max_retries + 1):
        try:
            raw = _post_json(url, headers, payload, timeout)
        except httpx.TimeoutException as exc:
            last_error = ModelGatewayError("MODEL_TIMEOUT", "模型请求超时。", retryable=True)
            if attempt < max_retries:
                time.sleep(0.35 * (attempt + 1))
                continue
            raise last_error from exc
        except httpx.HTTPError as exc:
            last_error = ModelGatewayError("MODEL_NETWORK_ERROR", "无法连接模型网关。", retryable=True)
            if attempt < max_retries:
                time.sleep(0.35 * (attempt + 1))
                continue
            raise last_error from exc
        status = int(raw.get("status_code") or 0)
        text = str(raw.get("text") or "")
        if 200 <= status < 300:
            try:
                data = json.loads(text)
            except Exception as exc:
                raise ModelGatewayError("MODEL_INVALID_RESPONSE", "模型网关返回非 JSON 响应。") from exc
            if not isinstance(data, dict):
                raise ModelGatewayError("MODEL_INVALID_RESPONSE", "模型网关响应格式无效。")
            content = _extract_message_content(data)
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            return {
                "content": content,
                "model": str(data.get("model") or config.get("model")),
                "provider": provider,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": int(usage.get("total_tokens") or prompt_tokens + completion_tokens),
                    "cost_usd": _usage_cost(data, usage, config),
                },
                "latency_ms": int((time.time() - started) * 1000),
                "response_id": data.get("id"),
            }
        safe = _sanitize_error(text, secret)
        if status in (401, 403):
            raise ModelGatewayError(
                "MODEL_AUTH_FAILED", f"模型网关拒绝凭据（HTTP {status}）。", status_code=status
            )
        if status == 429 or status >= 500:
            last_error = ModelGatewayError(
                "MODEL_UPSTREAM_ERROR", f"模型网关暂时不可用（HTTP {status}）：{safe[:160]}",
                retryable=True, status_code=status,
            )
            if attempt < max_retries:
                time.sleep(0.35 * (attempt + 1))
                continue
            raise last_error
        raise ModelGatewayError(
            "MODEL_REQUEST_REJECTED", f"模型网关拒绝请求（HTTP {status}）：{safe[:160]}",
            status_code=status,
        )
    raise last_error or ModelGatewayError("MODEL_UPSTREAM_ERROR", "模型调用失败。")


def extract_json(content: str) -> Dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ModelGatewayError("MODEL_INVALID_JSON", "模型未返回 JSON 对象。")
        try:
            data = json.loads(text[start:end + 1])
        except Exception as exc:
            raise ModelGatewayError("MODEL_INVALID_JSON", "模型返回的 JSON 无法解析。") from exc
    if not isinstance(data, dict):
        raise ModelGatewayError("MODEL_INVALID_JSON", "模型返回内容必须是 JSON 对象。")
    return data


def encode_session_id(user_id: str) -> str:
    """Stable opaque routing id for providers that require a session header."""
    digest = base64.urlsafe_b64encode(hashlib.sha256(user_id.encode()).digest()[:12]).decode().rstrip("=")
    return f"fsr-{digest}"
