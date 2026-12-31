"""Outbound channel adapters for approved external notification channels.

Supported channel kinds: ``feishu``, ``wecom``, ``dingtalk``, ``bark``, ``webhook``
(generic webhook) and ``email`` (SMTP). ``in_app`` is not an external channel and
is never sent from this module.

Security contract:
- ``channel.enabled``, ``channel.approved`` and the effective external-delivery
  policy (database policy AND ``FSR_EXTERNAL_DELIVERY_ENABLED``) must all hold.
- Every HTTP(S) target passes ``collect.guard_outbound_url`` (scheme allowlist,
  ``FSR_ALLOWED_OUTBOUND_HOSTS`` allowlist, DNS resolution and private/metadata
  address rejection). Redirects are never followed automatically.
- Response bodies are capped at 256 KB, requests time out after 10 seconds.
- Credential references (``env:`` / ``dsh:`` / ``file:``) are resolved at call
  time. URLs, signing secrets, SMTP passwords and raw provider responses are
  never placed in results, receipts, logs, audits or API payloads.
- Transport failures after a request may have reached the provider are reported
  as ``unknown`` and are never automatically retried.

Result statuses: ``delivered``, ``retry_wait``, ``unknown``, ``dead``, ``failed``.
``failed`` with ``receipt["configError"]`` is a permanent configuration error.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import smtplib
import ssl
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlsplit, urlunsplit

import httpx

from . import collect, model_gateway, runtime_policy

logger = logging.getLogger("fsr.channel_adapters")

# httpx logs every request URL at INFO, including credential-bearing webhook
# paths and query parameters. This module owns those URLs, so keep the client
# request-line logger below INFO; our own failures are logged with redacted metadata.
_httpx_logger = logging.getLogger("httpx")
if _httpx_logger.level < logging.WARNING:
    _httpx_logger.setLevel(logging.WARNING)

STATUS_DELIVERED = "delivered"
STATUS_RETRY_WAIT = "retry_wait"
STATUS_UNKNOWN = "unknown"
STATUS_DEAD = "dead"
STATUS_FAILED = "failed"
VALID_STATUSES = (STATUS_DELIVERED, STATUS_RETRY_WAIT, STATUS_UNKNOWN, STATUS_DEAD, STATUS_FAILED)

HTTP_TIMEOUT_SECONDS = 10.0
SMTP_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 256 * 1024
RETRYABLE_HTTP_STATUSES = frozenset((429, 502, 503, 504))

HTTP_KINDS = frozenset(("webhook", "feishu", "wecom", "dingtalk", "bark"))
SUPPORTED_EXTERNAL_KINDS = HTTP_KINDS | frozenset(("email",))
GROUP_CHAT_KINDS = frozenset(("feishu", "wecom", "dingtalk"))

_KIND_ALIASES = {
    "in_app": "in_app",
    "inapp": "in_app",
    "webhook": "webhook",
    "generic": "webhook",
    "generic_webhook": "webhook",
    "generic-webhook": "webhook",
    "通用webhook": "webhook",
    "通用 webhook": "webhook",
    "feishu": "feishu",
    "lark": "feishu",
    "飞书": "feishu",
    "wecom": "wecom",
    "wechat": "wecom",
    "qywx": "wecom",
    "企业微信": "wecom",
    "企微": "wecom",
    "dingtalk": "dingtalk",
    "钉钉": "dingtalk",
    "bark": "bark",
    "email": "email",
    "mail": "email",
    "smtp": "email",
    "邮件": "email",
}

_URL_KEYS = (
    "webhookUrl", "webhook_url", "webhook", "url", "endpoint", "pushUrl", "push_url",
    "barkUrl", "bark_url", "apiUrl", "api_url",
)
_URL_REF_KEYS = (
    "webhookRef", "webhook_ref", "urlRef", "url_ref", "endpointRef", "endpoint_ref",
    "pushUrlRef", "push_url_ref",
)
_SECRET_REF_KEYS = (
    "secretRef", "secret_ref", "signingSecretRef", "signing_secret_ref",
    "signSecretRef", "sign_secret_ref", "webhookSecretRef", "webhook_secret_ref",
    "credentialRef", "credential_ref",
)
_SECRET_KEYS = (
    "secret", "signingSecret", "signing_secret", "signSecret", "sign_secret",
    "webhookSecret", "webhook_secret",
)
_REF_PREFIXES = ("env:", "dsh:", "file:")
_WEBHOOK_EXTRA_KEYS = ("eventId", "eventRevision", "kind", "deliveryId", "ruleId", "test")


class ChannelConfigError(Exception):
    """Configuration error raised before any external request is made."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ChannelResult:
    status: str
    provider_code: str
    provider_message: str
    retryable: bool = False
    http_status: Optional[int] = None
    receipt: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "providerCode": self.provider_code,
            "providerMessage": self.provider_message,
            "retryable": bool(self.retryable),
            "httpStatus": self.http_status,
            "receipt": dict(self.receipt or {}),
        }


SendResult = ChannelResult


@dataclass
class HttpResult:
    status_code: int
    body: bytes = b""
    too_large: bool = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_kind(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    low = text.lower()
    return _KIND_ALIASES.get(low, _KIND_ALIASES.get(text, low))


def _config_dict(channel: Any) -> Dict[str, Any]:
    config = getattr(channel, "config", None)
    return dict(config) if isinstance(config, dict) else {}


def _pick(config: Dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in config and config[name] is not None:
            value = config[name]
            if isinstance(value, str) and not value.strip():
                return None
            return value
    return None


def _resolve_ref(ref: str) -> str:
    try:
        return model_gateway.resolve_credential_ref(ref)
    except Exception:
        # Never forward the underlying message: it may include the reference name.
        raise ChannelConfigError("credential_unavailable", "渠道凭据引用不可用或未配置。") from None


def _resolve_value(value: Any, *, as_reference: bool = False) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ChannelConfigError("invalid_config", "渠道配置字段必须是字符串。")
    text = value.strip()
    if not text:
        return None
    if as_reference or text.lower().startswith(_REF_PREFIXES):
        return _resolve_ref(text)
    return text


def _resolve_webhook(channel: Any, kind: str, config: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Return (webhook URL, optional nested signing secret)."""
    raw = _pick(config, *_URL_KEYS)
    nested_secret: Optional[str] = None
    if isinstance(raw, dict):
        nested = raw
        nested_secret = _pick(nested, "secret", "signingSecret", "signSecret")
        raw = _pick(nested, "url", "webhookUrl", "webhook_url", "href", "endpoint")
    if raw is not None:
        url = _resolve_value(raw)
        if not url:
            raise ChannelConfigError("missing_webhook", "未配置渠道 Webhook 地址。")
        return url, nested_secret

    ref_value = _pick(config, *_URL_REF_KEYS)
    if ref_value is None and getattr(channel, "credential_ref", None):
        # Existing admin API stores the webhook reference in credentialRef. For
        # DingTalk (when no explicit secret is configured) the same column may
        # instead be the signing-secret reference, so only use it as a URL
        # reference when no configured URL exists.
        ref_value = str(channel.credential_ref)
    if ref_value is not None:
        url = _resolve_ref(str(ref_value))
        if not url:
            raise ChannelConfigError("missing_webhook", "未配置渠道 Webhook 地址。")
        return url, nested_secret
    raise ChannelConfigError("missing_webhook", "未配置渠道 Webhook 地址。")


def _resolve_signing_secret(channel: Any, config: Dict[str, Any], nested_secret: Optional[str] = None) -> Optional[str]:
    raw_ref = _pick(config, *_SECRET_REF_KEYS)
    if raw_ref is not None:
        return _resolve_ref(str(raw_ref))
    if nested_secret is not None:
        return _resolve_value(nested_secret)
    raw = _pick(config, *_SECRET_KEYS)
    if raw is not None:
        return _resolve_value(raw)
    if getattr(channel, "credential_ref", None):
        return _resolve_ref(str(channel.credential_ref))
    return None


def _validate_http_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ChannelConfigError("missing_webhook", "未配置渠道 Webhook 地址。")
    text = url.strip()
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ChannelConfigError("invalid_url", "Webhook 地址必须是有效的 http/https 地址。")
    if parsed.username or parsed.password:
        raise ChannelConfigError("invalid_url", "Webhook 地址不能包含内嵌凭据。")
    try:
        collect.guard_outbound_url(text)
    except collect.CollectError as exc:
        detail = str(exc)
        if "http/https" in detail:
            raise ChannelConfigError("invalid_url", "Webhook 地址必须是有效的 http/https 地址。") from None
        if "白名单" in detail:
            raise ChannelConfigError("outbound_blocked", "目标地址不在出站白名单内。") from None
        if "内网" in detail or "元数据" in detail:
            raise ChannelConfigError("outbound_blocked", "禁止访问内网或元数据地址。") from None
        raise ChannelConfigError("outbound_blocked", "目标主机无法解析或未通过出站安全校验。") from None
    return text


def _append_query(url: str, params: Dict[str, str]) -> str:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((key, str(value)) for key, value in params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _dingtalk_sign_raw(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def dingtalk_sign(secret: str, timestamp: str) -> str:
    """Base64(HMAC-SHA256(secret, "timestamp\\nsecret")) followed by URL encoding."""
    return quote_plus(_dingtalk_sign_raw(secret, timestamp))


# Backwards-friendly private alias for tests/callers.
_dingtalk_sign = dingtalk_sign


def _clean_text(value: Any, *, max_chars: int, single_line: bool = False) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        text = value.isoformat()
    else:
        text = str(value)
    text = text.replace("\x00", "")
    if single_line:
        text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    else:
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > max_chars:
        text = text[:max_chars]
    return text


def _clip_bytes(text: str, max_bytes: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[:max_bytes].decode("utf-8", errors="ignore") + "…"


def _normalize_message(message: Any) -> Dict[str, Any]:
    if message is None:
        raw: Dict[str, Any] = {}
    elif isinstance(message, str):
        raw = {"title": "Frontier Signal Radar通知", "text": message}
    elif isinstance(message, dict):
        raw = dict(message)
    else:
        raw = {"title": "Frontier Signal Radar通知", "text": str(message)}
    title = _clean_text(
        raw.get("title") or raw.get("subject") or raw.get("headline") or "Frontier Signal Radar通知",
        max_chars=300, single_line=True,
    ) or "Frontier Signal Radar通知"
    text = _clean_text(
        raw.get("text") if raw.get("text") is not None else (
            raw.get("body") if raw.get("body") is not None else (
                raw.get("summary") if raw.get("summary") is not None else raw.get("content")
            )
        ),
        max_chars=6000,
    )
    url = _clean_text(raw.get("url") or raw.get("link") or raw.get("eventUrl") or "", max_chars=1000, single_line=True)
    posted = raw.get("postedAt") if raw.get("postedAt") is not None else (
        raw.get("posted_at") if raw.get("posted_at") is not None else raw.get("publishedAt")
    )
    return {
        "title": title,
        "text": text,
        "author": _clean_text(raw.get("author") or raw.get("authorName") or "", max_chars=120, single_line=True),
        "url": url,
        "postedAt": _clean_text(posted or "", max_chars=80, single_line=True),
        "source": _clean_text(raw.get("source") or raw.get("sourceName") or "Frontier Signal Radar", max_chars=120, single_line=True),
        "_raw": raw,
    }


def _meta_line(message: Dict[str, Any]) -> str:
    parts = [message.get("author") or "", message.get("source") or "", message.get("postedAt") or ""]
    return " · ".join(part for part in parts if part)


def _render_plain(message: Dict[str, Any]) -> str:
    lines: List[str] = [message["title"]]
    if message.get("text"):
        lines.append("")
        lines.append(message["text"])
    if message.get("url"):
        lines.append(f"查看详情：{message['url']}")
    meta = _meta_line(message)
    if meta:
        lines.append("")
        lines.append(meta)
    return "\n".join(lines).strip()


def _render_markdown(message: Dict[str, Any]) -> str:
    blocks: List[str] = [f"### {message['title']}"]
    if message.get("text"):
        blocks.append(message["text"])
    if message.get("url"):
        blocks.append(f"[查看详情]({message['url']})")
    meta = _meta_line(message)
    if meta:
        blocks.append(f"> {meta}")
    return "\n\n".join(blocks).strip()


def _bark_body(message: Dict[str, Any]) -> str:
    parts: List[str] = []
    if message.get("text"):
        parts.append(message["text"])
    if message.get("url"):
        parts.append(message["url"])
    meta = _meta_line(message)
    if meta:
        parts.append(meta)
    return _clip_bytes("\n".join(parts).strip() or message["title"], 3500)


def _feishu_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "msg_type": "text",
        "content": {"text": _clip_bytes(_render_plain(message), 12000)},
    }


def _wecom_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "msgtype": "markdown",
        "markdown": {"content": _clip_bytes(_render_markdown(message), 3900)},
    }


def _dingtalk_payload(message: Dict[str, Any], timestamp: str, sign: str) -> Dict[str, Any]:
    return {
        "msgtype": "markdown",
        "markdown": {
            "title": _clean_text(message["title"], max_chars=64, single_line=True) or "Frontier Signal Radar通知",
            "text": _clip_bytes(_render_markdown(message), 18000),
        },
        "timestamp": timestamp,
        "sign": sign,
    }


def _bark_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"title": message["title"], "body": _bark_body(message)}
    if message.get("url"):
        payload["url"] = message["url"]
    return payload


def _webhook_payload(message: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "title": message["title"],
        "author": message["author"],
        "url": message["url"],
        "text": message["text"],
        "postedAt": message["postedAt"],
        "source": message["source"],
    }
    raw = message.get("_raw") or {}
    for key in _WEBHOOK_EXTRA_KEYS:
        value = raw.get(key)
        if isinstance(value, (str, int, float, bool)) and value is not None:
            payload[key] = value
    return payload


def _json_headers() -> Dict[str, str]:
    return {"Accept": "application/json"}


def _request(
    method: str,
    url: str,
    *,
    json_body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> HttpResult:
    """Perform one outbound HTTP request with redirects disabled and a body cap.

    Tests monkeypatch this function (or ``_post_json``) to avoid real network I/O;
    the adapter still validates the target URL before calling either function.
    """
    collect.guard_outbound_url(url)
    chunks: List[bytes] = []
    total = 0
    too_large = False
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        response = client.request(method, url, json=json_body, headers=headers or _json_headers())
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                too_large = True
                break
            chunks.append(chunk)
        return HttpResult(status_code=int(response.status_code), body=b"".join(chunks), too_large=too_large)


def _post_json(
    url: str,
    payload: Dict[str, Any],
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> HttpResult:
    return _request("POST", url, json_body=payload, headers=headers, timeout=timeout)


def _send_smtp(
    *,
    host: str,
    port: int,
    use_ssl: bool,
    start_tls: bool,
    username: str,
    password: str,
    from_addr: str,
    to_addrs: List[str],
    subject: str,
    body: str,
    timeout: float = SMTP_TIMEOUT_SECONDS,
) -> str:
    """Deliver one plain-text email via SMTP/SMTPS. Tests monkeypatch this function."""
    message_id = f"<{uuid.uuid4().hex}@frontier-signal-radar.local>"
    message = EmailMessage()
    message["Subject"] = _clean_text(subject, max_chars=300, single_line=True) or "Frontier Signal Radar通知"
    message["From"] = from_addr
    message["To"] = ", ".join(to_addrs)
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = message_id
    message.set_content(body or "")
    if use_ssl:
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            host, port, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        client = smtplib.SMTP(host, port, timeout=timeout)
    try:
        client.ehlo()
        if start_tls:
            client.starttls(context=ssl.create_default_context())
            client.ehlo()
        if username and password:
            client.login(username, password)
        client.sendmail(from_addr, to_addrs, message.as_bytes())
    finally:
        try:
            client.quit()
        except Exception:
            pass
    return message_id


def _parse_bool(value: Any, default: Optional[bool] = None) -> Optional[bool]:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    raise ChannelConfigError("invalid_smtp_config", "SMTP 安全选项必须是布尔值。")


def _delivery_policy_enabled(db: Any) -> bool:
    own = False
    session = db
    try:
        if session is None:
            from .. import db as db_module

            session = db_module.SessionLocal()
            own = True
        status = runtime_policy.external_delivery_status(session)
        return bool(status.get("enabled"))
    except Exception:
        # Fail closed when the effective policy cannot be determined.
        return False
    finally:
        if own and session is not None:
            try:
                session.close()
            except Exception:
                pass


def _gate_result(kind: str, code: str, message: str) -> ChannelResult:
    return ChannelResult(
        status=STATUS_FAILED,
        provider_code=code,
        provider_message=message,
        retryable=False,
        http_status=None,
        receipt={
            "channel": kind,
            "providerCode": code,
            "blocked": True,
            "sent": False,
            "recordedAt": _now_iso(),
        },
    )


def _is_legacy_placeholder(channel: Any, kind: str) -> bool:
    """Only the seeded legacy placeholder is reported as "adapter not configured".

    Newly created channels without a usable endpoint are configuration errors (422
    in the admin test endpoint, ``channel_config_error`` in worker receipts).
    """
    if kind == "email":
        return False
    config = _config_dict(channel)
    endpoint_keys = set(_URL_KEYS) | set(_URL_REF_KEYS)
    if any(key in config and config.get(key) not in (None, "") for key in endpoint_keys):
        return False
    if getattr(channel, "credential_ref", None):
        return False
    if any(key in config for key in _SECRET_KEYS + _SECRET_REF_KEYS):
        return False
    return "displayHost" in config


def _config_error_result(channel: Any, kind: str, exc: ChannelConfigError) -> ChannelResult:
    legacy = exc.code == "missing_webhook" and _is_legacy_placeholder(channel, kind)
    return ChannelResult(
        status=STATUS_FAILED,
        provider_code=exc.code,
        provider_message=exc.message,
        retryable=False,
        http_status=None,
        receipt={
            "channel": kind,
            "providerCode": exc.code,
            "configError": True,
            "sent": False,
            "legacyPlaceholder": bool(legacy),
            "recordedAt": _now_iso(),
        },
    )


def _business_code(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    return str(value).strip()[:64]


def _json_object(body: bytes) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _http_receipt(kind: str, code: str, status: int, *, delivered: bool, uncertain: bool = False, business_error: bool = False) -> Dict[str, Any]:
    receipt: Dict[str, Any] = {
        "channel": kind,
        "providerCode": code,
        "httpStatus": status,
        "recordedAt": _now_iso(),
    }
    if uncertain:
        receipt["uncertain"] = True
        receipt["acknowledged"] = False
    else:
        receipt["delivered"] = bool(delivered)
        receipt["acknowledged"] = bool(delivered)
    if business_error:
        receipt["businessError"] = True
    return receipt


def _http_failure(kind: str, label: str, status: int) -> ChannelResult:
    if status == 429:
        code, message, retryable, state = "http_429", f"{label}触发限流，稍后重试。", True, STATUS_RETRY_WAIT
    elif status in RETRYABLE_HTTP_STATUSES:
        code, message, retryable, state = f"http_{status}", f"{label}暂时不可用，稍后重试。", True, STATUS_RETRY_WAIT
    elif status == 401:
        code, message, retryable, state = "http_401", f"{label}鉴权失败，请检查凭据配置。", False, STATUS_FAILED
    elif status == 403:
        code, message, retryable, state = "http_403", f"{label}拒绝访问，请检查渠道权限。", False, STATUS_FAILED
    elif 300 <= status < 400:
        code, message, retryable, state = "redirect_not_allowed", f"{label}返回重定向，未自动跟随。", False, STATUS_FAILED
    elif 400 <= status < 500:
        code, message, retryable, state = f"http_{status}", f"{label}拒绝了请求（HTTP {status}）。", False, STATUS_FAILED
    elif 500 <= status < 600:
        code, message, retryable, state = f"http_{status}", f"{label}返回服务端错误，投递结果未知。", False, STATUS_UNKNOWN
    else:
        code, message, retryable, state = f"http_{status}", f"{label}返回异常状态，投递结果未知。", False, STATUS_UNKNOWN
    uncertain = state == STATUS_UNKNOWN
    return ChannelResult(
        status=state,
        provider_code=code,
        provider_message=message,
        retryable=retryable,
        http_status=status,
        receipt=_http_receipt(kind, code, status, delivered=False, uncertain=uncertain),
    )


def _interpret_http(
    kind: str,
    label: str,
    result: HttpResult,
    *,
    success_codes: Optional[Tuple[str, ...]],
    code_keys: Tuple[str, ...],
) -> ChannelResult:
    status = int(result.status_code)
    if status in RETRYABLE_HTTP_STATUSES:
        return _http_failure(kind, label, status)
    if not 200 <= status < 300:
        return _http_failure(kind, label, status)

    if kind == "webhook":
        code = f"http_{status}"
        return ChannelResult(
            status=STATUS_DELIVERED,
            provider_code=code,
            provider_message="渠道已确认接收。",
            retryable=False,
            http_status=status,
            receipt=_http_receipt(kind, code, status, delivered=True),
        )

    if result.too_large:
        code = "invalid_response"
        return ChannelResult(
            status=STATUS_UNKNOWN,
            provider_code=code,
            provider_message=f"{label}响应超过大小限制，投递结果未知。",
            retryable=False,
            http_status=status,
            receipt=_http_receipt(kind, code, status, delivered=False, uncertain=True),
        )
    data = _json_object(result.body)
    if data is None:
        code = "invalid_response"
        return ChannelResult(
            status=STATUS_UNKNOWN,
            provider_code=code,
            provider_message=f"{label}响应无法解析，投递结果未知。",
            retryable=False,
            http_status=status,
            receipt=_http_receipt(kind, code, status, delivered=False, uncertain=True),
        )
    raw_code = None
    for key in code_keys:
        if key in data and data[key] is not None:
            raw_code = data[key]
            break
    if raw_code is None:
        code = "invalid_response"
        return ChannelResult(
            status=STATUS_UNKNOWN,
            provider_code=code,
            provider_message=f"{label}响应缺少业务状态码，投递结果未知。",
            retryable=False,
            http_status=status,
            receipt=_http_receipt(kind, code, status, delivered=False, uncertain=True),
        )
    code = _business_code(raw_code)
    if success_codes is not None and code in success_codes:
        return ChannelResult(
            status=STATUS_DELIVERED,
            provider_code=code,
            provider_message="渠道已确认接收。",
            retryable=False,
            http_status=status,
            receipt=_http_receipt(kind, code, status, delivered=True),
        )
    return ChannelResult(
        status=STATUS_FAILED,
        provider_code=code or "business_error",
        provider_message=f"{label}返回业务错误。",
        retryable=False,
        http_status=status,
        receipt=_http_receipt(kind, code or "business_error", status, delivered=False, business_error=True),
    )


def _send_http(channel: Any, kind: str, message: Any) -> ChannelResult:
    config = _config_dict(channel)
    url, nested_secret = _resolve_webhook(channel, kind, config)
    url = _validate_http_url(url)
    normalized = _normalize_message(message)

    if kind == "feishu":
        payload = _feishu_payload(normalized)
        result = _post_json(url, payload, headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
        return _interpret_http(kind, "飞书", result, success_codes=("0",), code_keys=("code", "StatusCode"))
    if kind == "wecom":
        payload = _wecom_payload(normalized)
        result = _post_json(url, payload, headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
        return _interpret_http(kind, "企业微信", result, success_codes=("0",), code_keys=("errcode", "code", "StatusCode"))
    if kind == "dingtalk":
        secret = _resolve_signing_secret(channel, config, nested_secret)
        if not secret:
            raise ChannelConfigError("missing_secret", "钉钉渠道未配置签名密钥引用。")
        timestamp = str(int(time.time() * 1000))
        sign_encoded = dingtalk_sign(secret, timestamp)
        signed_url = _validate_http_url(_append_query(url, {"timestamp": timestamp, "sign": _dingtalk_sign_raw(secret, timestamp)}))
        payload = _dingtalk_payload(normalized, timestamp, sign_encoded)
        result = _post_json(signed_url, payload, headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
        return _interpret_http(kind, "钉钉", result, success_codes=("0",), code_keys=("errcode", "code", "StatusCode"))
    if kind == "bark":
        method = str(_pick(config, "method", "httpMethod", "http_method") or "POST").strip().upper()
        if method not in ("POST", "GET"):
            raise ChannelConfigError("invalid_config", "Bark 请求方法仅支持 POST 或 GET。")
        if method == "GET":
            params = {"title": normalized["title"], "body": _bark_body(normalized)}
            if normalized.get("url"):
                params["url"] = normalized["url"]
            get_url = _validate_http_url(_append_query(url, params))
            result = _request("GET", get_url, headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
        else:
            result = _post_json(url, _bark_payload(normalized), headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
        return _interpret_http(kind, "Bark", result, success_codes=("200",), code_keys=("code",))
    # Generic webhook.
    payload = _webhook_payload(normalized)
    result = _post_json(url, payload, headers=_json_headers(), timeout=HTTP_TIMEOUT_SECONDS)
    return _interpret_http(kind, "通用 Webhook", result, success_codes=None, code_keys=())


def _valid_address(value: str) -> bool:
    return (
        isinstance(value, str)
        and "@" in value
        and "\r" not in value
        and "\n" not in value
        and len(value) <= 320
        and not any(ch.isspace() for ch in value.strip())
    )


def _address_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = value.replace(";", ",").split(",")
    elif isinstance(value, (list, tuple)):
        raw_items = [str(item) for item in value]
    else:
        raise ChannelConfigError("invalid_smtp_config", "邮件收件人配置格式无效。")
    out: List[str] = []
    for item in raw_items:
        text = str(item).strip()
        if not text:
            continue
        if not _valid_address(text):
            raise ChannelConfigError("invalid_smtp_config", "邮件地址配置格式无效。")
        if text not in out:
            out.append(text)
    if len(out) > 50:
        raise ChannelConfigError("invalid_smtp_config", "邮件收件人数量超过限制。")
    return out


def _send_email(channel: Any, message: Any) -> ChannelResult:
    config = _config_dict(channel)
    host_raw = _pick(config, "smtpHost", "smtp_host", "host")
    if not isinstance(host_raw, str) or not host_raw.strip():
        raise ChannelConfigError("missing_smtp_config", "邮件渠道缺少 SMTP 主机配置。")
    host = host_raw.strip()
    if "://" in host or "/" in host or any(ch.isspace() for ch in host):
        raise ChannelConfigError("invalid_smtp_config", "SMTP 主机配置无效。")
    port_raw = _pick(config, "smtpPort", "smtp_port", "port")
    try:
        port = int(port_raw) if port_raw not in (None, "") else None
    except (TypeError, ValueError):
        raise ChannelConfigError("invalid_smtp_config", "SMTP 端口配置无效。") from None
    use_ssl = _parse_bool(_pick(config, "useSsl", "use_ssl", "ssl"))
    start_tls = _parse_bool(_pick(config, "startTls", "start_tls", "starttls"))
    if port is None:
        if use_ssl:
            port = 465
        elif start_tls is False:
            port = 25
        else:
            port = 587
    if not 1 <= port <= 65535:
        raise ChannelConfigError("invalid_smtp_config", "SMTP 端口必须在 1-65535 之间。")
    if use_ssl is None and start_tls is None:
        use_ssl = port == 465
        start_tls = port == 587
    elif use_ssl is None:
        use_ssl = False
    elif start_tls is None:
        start_tls = False
    if use_ssl and start_tls:
        raise ChannelConfigError("invalid_smtp_config", "SMTP 不能同时启用 useSsl 与 startTls。")

    host_for_guard = f"[{host}]" if ":" in host and not host.startswith("[") else host
    try:
        collect.guard_outbound_url(f"https://{host_for_guard}:{port}")
    except collect.CollectError as exc:
        detail = str(exc)
        if "白名单" in detail:
            raise ChannelConfigError("outbound_blocked", "SMTP 主机不在出站白名单内。") from None
        raise ChannelConfigError("outbound_blocked", "SMTP 主机未通过出站安全校验。") from None

    from_raw = _pick(config, "from", "fromAddress", "from_address", "sender", "mailFrom", "mail_from")
    if not isinstance(from_raw, str) or not _valid_address(from_raw.strip()):
        raise ChannelConfigError("missing_smtp_config", "邮件渠道缺少有效的发件人地址。")
    from_addr = from_raw.strip()
    to_addrs = _address_list(_pick(config, "to", "recipients", "toAddresses", "to_addresses"))
    if not to_addrs:
        raise ChannelConfigError("missing_smtp_config", "邮件渠道缺少收件人地址。")

    user_ref = _pick(config, "smtpUserRef", "smtp_user_ref", "userRef", "user_ref")
    if user_ref is None:
        user_alt = _pick(config, "smtpUser", "smtp_user", "username")
        username = _resolve_value(user_alt, as_reference=False) if user_alt is not None else None
    else:
        username = _resolve_ref(str(user_ref))
    pass_ref = _pick(config, "smtpPassRef", "smtp_pass_ref", "passRef", "pass_ref")
    if pass_ref is None:
        pass_alt = _pick(config, "smtpPass", "smtp_pass", "password")
        password = _resolve_value(pass_alt, as_reference=False) if pass_alt is not None else None
    else:
        password = _resolve_ref(str(pass_ref))
    if not username or not password:
        raise ChannelConfigError("missing_email_credentials", "邮件渠道未配置 SMTP 用户或密码引用。")

    normalized = _normalize_message(message)
    subject = _clean_text(normalized["title"], max_chars=300, single_line=True) or "Frontier Signal Radar通知"
    body = _clip_bytes(_render_plain(normalized), 100000)
    try:
        message_id = _send_smtp(
            host=host,
            port=port,
            use_ssl=bool(use_ssl),
            start_tls=bool(start_tls),
            username=username,
            password=password,
            from_addr=from_addr,
            to_addrs=to_addrs,
            subject=subject,
            body=body,
            timeout=SMTP_TIMEOUT_SECONDS,
        )
    except smtplib.SMTPAuthenticationError:
        return _smtp_failure("smtp_auth_failed", "SMTP 鉴权失败，请检查凭据引用。", STATUS_FAILED, False)
    except smtplib.SMTPRecipientsRefused:
        return _smtp_failure("smtp_recipients_refused", "SMTP 服务器拒绝了收件人。", STATUS_FAILED, False)
    except smtplib.SMTPResponseException as exc:
        code = int(getattr(exc, "smtp_code", 0) or 0)
        if 400 <= code < 500:
            return _smtp_failure("smtp_temporary_failure", "SMTP 服务器暂时拒绝，稍后重试。", STATUS_RETRY_WAIT, True)
        if 500 <= code < 600:
            return _smtp_failure("smtp_permanent_failure", "SMTP 服务器永久拒绝。", STATUS_FAILED, False)
        return _smtp_failure("smtp_error", "SMTP 发送异常，投递结果未知。", STATUS_UNKNOWN, False)
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        logger.warning("smtp delivery uncertain kind=email code=smtp_connection_error exc=%s", type(exc).__name__)
        return _smtp_failure("smtp_connection_error", "SMTP 连接异常或超时，投递结果未知。", STATUS_UNKNOWN, False)
    except Exception as exc:
        logger.warning("smtp delivery uncertain kind=email code=smtp_error exc=%s", type(exc).__name__)
        return _smtp_failure("smtp_error", "SMTP 发送异常，投递结果未知。", STATUS_UNKNOWN, False)

    receipt = {
        "channel": "email",
        "providerCode": "smtp_accepted",
        "delivered": True,
        "acknowledged": True,
        "recipientCount": len(to_addrs),
        "recordedAt": _now_iso(),
    }
    safe_id = _clean_text(message_id, max_chars=160, single_line=True) if message_id else ""
    if safe_id:
        receipt["messageId"] = safe_id
    return ChannelResult(
        status=STATUS_DELIVERED,
        provider_code="smtp_accepted",
        provider_message="已提交 SMTP 服务器。",
        retryable=False,
        http_status=None,
        receipt=receipt,
    )


def _smtp_failure(code: str, message: str, state: str, retryable: bool) -> ChannelResult:
    uncertain = state == STATUS_UNKNOWN
    receipt: Dict[str, Any] = {
        "channel": "email",
        "providerCode": code,
        "delivered": False if not uncertain else None,
        "acknowledged": False,
        "recordedAt": _now_iso(),
    }
    if uncertain:
        receipt["uncertain"] = True
    return ChannelResult(
        status=state,
        provider_code=code,
        provider_message=message,
        retryable=retryable,
        http_status=None,
        receipt=receipt,
    )


def send_external_channel(channel: Any, message: Any, *, db: Any = None) -> ChannelResult:
    """Send a message through one external channel with all safety gates applied.

    ``channel`` is a ``Channel`` model instance (or duck-typed object with kind,
    enabled, approved, config and credential_ref). ``db`` is used to read the
    effective outbound policy; when omitted a short-lived application session is
    opened. The function never raises for provider or configuration failures: it
    returns a ``ChannelResult`` whose status is one of delivered / retry_wait /
    unknown / dead / failed.
    """
    kind = _normalize_kind(getattr(channel, "kind", None))
    if kind == "in_app":
        return ChannelResult(
            status=STATUS_FAILED,
            provider_code="in_app_not_external",
            provider_message="站内渠道不经过外部适配器。",
            retryable=False,
            http_status=None,
            receipt={"channel": "in_app", "inApp": True, "sent": False, "recordedAt": _now_iso()},
        )
    if not bool(getattr(channel, "enabled", False)):
        return _gate_result(kind or "unknown", "channel_disabled", "渠道未启用，未发起外发。")
    if not bool(getattr(channel, "approved", False)):
        return _gate_result(kind or "unknown", "channel_not_approved", "渠道未审批，未发起外发。")
    if not _delivery_policy_enabled(db):
        return _gate_result(kind or "unknown", "external_delivery_disabled", "外部投递未生效，未发起外发。")
    if kind not in SUPPORTED_EXTERNAL_KINDS:
        return _config_error_result(channel, kind or "unknown", ChannelConfigError("unsupported_kind", "不支持的渠道类型。"))

    try:
        if kind == "email":
            return _send_email(channel, message)
        return _send_http(channel, kind, message)
    except ChannelConfigError as exc:
        return _config_error_result(channel, kind, exc)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        code = "timeout" if isinstance(exc, httpx.TimeoutException) else "transport_error"
        logger.warning("http delivery uncertain channel=%s kind=%s code=%s exc=%s", getattr(channel, "id", "-"), kind, code, type(exc).__name__)
        return ChannelResult(
            status=STATUS_UNKNOWN,
            provider_code=code,
            provider_message="渠道请求超时或连接中断，投递结果未知。",
            retryable=False,
            http_status=None,
            receipt={
                "channel": kind,
                "providerCode": code,
                "uncertain": True,
                "acknowledged": False,
                "recordedAt": _now_iso(),
            },
        )
    except Exception as exc:
        logger.warning("channel delivery uncertain channel=%s kind=%s exc=%s", getattr(channel, "id", "-"), kind, type(exc).__name__)
        return ChannelResult(
            status=STATUS_UNKNOWN,
            provider_code="adapter_error",
            provider_message="渠道发送异常，投递结果未知。",
            retryable=False,
            http_status=None,
            receipt={
                "channel": kind,
                "providerCode": "adapter_error",
                "uncertain": True,
                "acknowledged": False,
                "recordedAt": _now_iso(),
            },
        )
