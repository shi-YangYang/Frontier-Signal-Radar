from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, unquote, urlencode, urlsplit

import httpx
import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..config import Settings, get_settings
from ..models import Membership, User

logger = logging.getLogger("fsr.oidc")

STATE_COOKIE = "fsr_oidc_state"
STATE_COOKIE_PATH = "/"
STATE_TTL_SECONDS = 600
CLOCK_LEEWAY_SECONDS = 60
ID_TOKEN_MAX_AGE_SECONDS = 3600
DISCOVERY_TTL_SECONDS = 300
JWKS_TTL_SECONDS = 300
ALLOWED_ID_TOKEN_ALGS = ("RS256", "ES256")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")

_cache_lock = threading.Lock()
_discovery_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_jwks_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_used_states: Dict[str, float] = {}


class OIDCError(Exception):
    """Safe, categorized OIDC failure. Messages never contain upstream payloads or credentials."""

    def __init__(self, code: str, message: str, status_code: int = 400, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


def clear_caches() -> None:
    with _cache_lock:
        _discovery_cache.clear()
        _jwks_cache.clear()
        _used_states.clear()


def is_configured(settings: Optional[Settings] = None) -> bool:
    current = settings or get_settings()
    return bool(
        current.oidc_enabled
        and (current.oidc_issuer or "").strip()
        and (current.oidc_client_id or "").strip()
    )


def _require_configured(settings: Settings) -> str:
    if not is_configured(settings):
        raise OIDCError("OIDC_NOT_CONFIGURED", "OIDC 未配置，当前仅支持本地账号登录。", 503)
    return (settings.oidc_issuer or "").strip()


def _is_loopback_host(host: Optional[str]) -> bool:
    if not host:
        return False
    lowered = host.strip().lower()
    if lowered in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def _validate_issuer_url(issuer: str) -> None:
    parts = urlsplit(issuer)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise OIDCError("OIDC_CONFIG_INVALID", "OIDC issuer 配置无效。", 503)
    if parts.username or parts.password or parts.fragment or parts.query:
        raise OIDCError("OIDC_CONFIG_INVALID", "OIDC issuer 配置无效。", 503)
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        address = None
    if address is not None and (
        address.is_link_local or address.is_unspecified or address.is_multicast
    ):
        raise OIDCError("OIDC_CONFIG_INVALID", "OIDC issuer 地址不被允许。", 503)
    if parts.scheme == "http" and not _is_loopback_host(parts.hostname):
        raise OIDCError("OIDC_CONFIG_INVALID", "OIDC issuer 必须使用 HTTPS（本地回环地址除外）。", 503)


def _validate_endpoint_url(
    url: Any,
    name: str,
    *,
    trusted: bool,
    issuer_host: Optional[str],
) -> str:
    if not isinstance(url, str) or not url.strip():
        raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 缺失。", 503)
    value = url.strip()
    parts = urlsplit(value)
    host = parts.hostname
    if parts.scheme not in ("https", "http") or not host:
        raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 地址无效。", 503)
    if parts.username or parts.password or parts.fragment:
        raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 地址无效。", 503)
    loopback_issuer = bool(issuer_host and _is_loopback_host(issuer_host))
    if parts.scheme == "http" and not (trusted or (loopback_issuer and _is_loopback_host(host))):
        raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 必须使用 HTTPS。", 503)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if (
            address.is_link_local
            or address.is_unspecified
            or address.is_multicast
            or address.is_reserved
        ):
            raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 地址不被允许。", 503)
        if not trusted and address.is_private and not (address.is_loopback and loopback_issuer):
            raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 地址不被允许。", 503)
    elif not trusted and host.strip().lower().endswith(".localhost") and not loopback_issuer:
        raise OIDCError("OIDC_DISCOVERY_INVALID", f"OIDC {name} 地址不被允许。", 503)
    return value


def _timeout_seconds(settings: Settings) -> float:
    try:
        value = float(settings.oidc_http_timeout_seconds)
    except (TypeError, ValueError):
        return 5.0
    if value <= 0:
        return 5.0
    return value


def _http_client() -> httpx.Client:
    settings = get_settings()
    return httpx.Client(timeout=_timeout_seconds(settings), follow_redirects=False)


def _http_get_json(url: str, *, purpose: str = "DISCOVERY") -> Any:
    try:
        with _http_client() as client:
            response = client.get(url, headers={"Accept": "application/json"})
    except httpx.TimeoutException:
        raise OIDCError("OIDC_UPSTREAM_TIMEOUT", "身份提供方响应超时，请稍后重试。", 503, True)
    except httpx.HTTPError:
        raise OIDCError("OIDC_UPSTREAM_UNAVAILABLE", "身份提供方暂时不可用，请稍后重试。", 503, True)
    if response.status_code != 200:
        retryable = response.status_code >= 500 or response.status_code == 429
        raise OIDCError(f"OIDC_{purpose}_FAILED", "身份提供方返回异常。", 503, retryable)
    try:
        return response.json()
    except ValueError:
        raise OIDCError(f"OIDC_{purpose}_INVALID", "身份提供方响应格式无效。", 503)


def _http_post_form(url: str, data: Dict[str, str], headers: Optional[Dict[str, str]] = None) -> Any:
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    try:
        with _http_client() as client:
            response = client.post(url, data=data, headers=request_headers)
    except httpx.TimeoutException:
        raise OIDCError("OIDC_UPSTREAM_TIMEOUT", "身份提供方响应超时，请稍后重试。", 503, True)
    except httpx.HTTPError:
        raise OIDCError("OIDC_UPSTREAM_UNAVAILABLE", "身份提供方暂时不可用，请稍后重试。", 503, True)
    if response.status_code != 200:
        retryable = response.status_code >= 500 or response.status_code == 429
        raise OIDCError("OIDC_TOKEN_EXCHANGE_FAILED", "登录凭证交换失败，请重新登录。", 503, retryable)
    try:
        return response.json()
    except ValueError:
        raise OIDCError("OIDC_TOKEN_RESPONSE_INVALID", "身份提供方响应格式无效。", 503)


def _explicit_endpoints(settings: Settings) -> Dict[str, str]:
    endpoints: Dict[str, str] = {}
    for field, key in (
        ("oidc_authorization_endpoint", "authorization_endpoint"),
        ("oidc_token_endpoint", "token_endpoint"),
        ("oidc_jwks_uri", "jwks_uri"),
        ("oidc_userinfo_endpoint", "userinfo_endpoint"),
    ):
        value = getattr(settings, field, None)
        if isinstance(value, str) and value.strip():
            endpoints[key] = value.strip()
    return endpoints


def _validate_metadata(
    raw: Any,
    issuer: str,
    settings: Settings,
    *,
    issuer_host: str,
) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise OIDCError("OIDC_DISCOVERY_INVALID", "身份提供方发现文档格式无效。", 503)
    metadata = dict(raw)
    if metadata.get("issuer") != issuer:
        raise OIDCError("OIDC_DISCOVERY_ISSUER_MISMATCH", "身份提供方 issuer 与配置不一致。", 503)
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        metadata[key] = _validate_endpoint_url(
            metadata.get(key), key, trusted=False, issuer_host=issuer_host
        )
    if metadata.get("userinfo_endpoint") is not None:
        metadata["userinfo_endpoint"] = _validate_endpoint_url(
            metadata.get("userinfo_endpoint"), "userinfo_endpoint", trusted=False, issuer_host=issuer_host
        )
    methods = metadata.get("token_endpoint_auth_methods_supported")
    if methods is None:
        methods = ["client_secret_basic"]
    if not isinstance(methods, list) or not all(isinstance(item, str) for item in methods):
        raise OIDCError("OIDC_DISCOVERY_INVALID", "身份提供方发现文档格式无效。", 503)
    metadata["token_endpoint_auth_methods_supported"] = list(methods)
    # Admin-provided endpoint overrides are trusted and skip discovery when complete.
    overrides = _explicit_endpoints(settings)
    for key, value in overrides.items():
        metadata[key] = _validate_endpoint_url(value, key, trusted=True, issuer_host=issuer_host)
    return metadata


def get_discovery(settings: Optional[Settings] = None) -> Dict[str, Any]:
    current = settings or get_settings()
    issuer = _require_configured(current)
    _validate_issuer_url(issuer)
    issuer_host = urlsplit(issuer).hostname
    overrides = _explicit_endpoints(current)
    if all(key in overrides for key in ("authorization_endpoint", "token_endpoint", "jwks_uri")):
        metadata: Dict[str, Any] = {
            "issuer": issuer,
            "authorization_endpoint": _validate_endpoint_url(
                overrides["authorization_endpoint"], "authorization_endpoint", trusted=True, issuer_host=issuer_host
            ),
            "token_endpoint": _validate_endpoint_url(
                overrides["token_endpoint"], "token_endpoint", trusted=True, issuer_host=issuer_host
            ),
            "jwks_uri": _validate_endpoint_url(
                overrides["jwks_uri"], "jwks_uri", trusted=True, issuer_host=issuer_host
            ),
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }
        if "userinfo_endpoint" in overrides:
            metadata["userinfo_endpoint"] = _validate_endpoint_url(
                overrides["userinfo_endpoint"], "userinfo_endpoint", trusted=True, issuer_host=issuer_host
            )
        return metadata

    now = time.time()
    with _cache_lock:
        cached = _discovery_cache.get(issuer)
    if cached is not None and now - cached[0] < DISCOVERY_TTL_SECONDS:
        cached_metadata = dict(cached[1])
        for key, value in overrides.items():
            cached_metadata[key] = _validate_endpoint_url(value, key, trusted=True, issuer_host=issuer_host)
        return cached_metadata

    discovery_url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    raw = _http_get_json(discovery_url, purpose="DISCOVERY")
    metadata = _validate_metadata(raw, issuer, current, issuer_host=issuer_host or "")
    with _cache_lock:
        _discovery_cache[issuer] = (time.time(), dict(metadata))
    return metadata


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode("ascii"))


def pkce_challenge(verifier: str) -> str:
    return _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


def safe_return_to(raw: Optional[str]) -> Optional[str]:
    if raw is None or not isinstance(raw, str):
        return None
    if raw != raw.strip():
        return None
    if not raw or len(raw) > 512:
        return None
    if not raw.startswith("/") or raw.startswith("//") or "\\" in raw:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return None
    decoded = unquote(raw)
    if "\\" in decoded or decoded.startswith("//"):
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        return None
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return None
    if not parts.path.startswith("/") or parts.path.startswith("//"):
        return None
    if parts.path == "/login" or parts.path.startswith("/login/"):
        return None
    return raw


def _state_signature(body: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()


def _encode_state_cookie(payload: Dict[str, Any], settings: Optional[Settings] = None) -> str:
    current = settings or get_settings()
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    body = _b64url_encode(raw)
    signature = _state_signature(body, current.secret_key or "")
    return f"{body}.{signature}"


def _decode_state_cookie(value: Any, settings: Optional[Settings] = None) -> Dict[str, Any]:
    current = settings or get_settings()
    if not isinstance(value, str) or "." not in value or len(value) > 4096:
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    parts = value.split(".")
    if len(parts) != 2:
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    body, signature = parts
    expected = _state_signature(body, current.secret_key or "")
    if not hmac.compare_digest(signature.encode("ascii", "ignore"), expected.encode("ascii")):
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception:
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    if not isinstance(payload, dict):
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    for key in ("state", "nonce", "code_verifier", "redirect_uri"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    if not PKCE_VERIFIER_RE.match(payload["code_verifier"]):
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    redirect_parts = urlsplit(payload["redirect_uri"])
    if redirect_parts.scheme not in ("https", "http") or not redirect_parts.netloc:
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    issued_at = payload.get("issued_at")
    if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
        raise OIDCError("OIDC_STATE_INVALID", "登录状态无效，请重新发起登录。", 400)
    now = time.time()
    if issued_at > now + CLOCK_LEEWAY_SECONDS or now - issued_at > STATE_TTL_SECONDS:
        raise OIDCError("OIDC_STATE_EXPIRED", "登录状态已过期，请重新发起登录。", 400)
    return_to = payload.get("return_to")
    payload["return_to"] = safe_return_to(return_to) if isinstance(return_to, str) else None
    return payload


def validate_state(
    cookie_value: Optional[str],
    query_state: Optional[str],
    settings: Optional[Settings] = None,
    *,
    consume: bool = False,
) -> Dict[str, Any]:
    current = settings or get_settings()
    if not cookie_value:
        raise OIDCError("OIDC_STATE_MISSING", "登录状态缺失，请重新发起登录。", 400)
    payload = _decode_state_cookie(cookie_value, current)
    if not isinstance(query_state, str) or not query_state:
        raise OIDCError("OIDC_STATE_MISSING", "登录状态缺失，请重新发起登录。", 400)
    if not hmac.compare_digest(payload["state"].encode("utf-8"), query_state.encode("utf-8")):
        raise OIDCError("OIDC_STATE_MISMATCH", "登录状态不匹配，请重新发起登录。", 400)
    if consume:
        now = time.time()
        with _cache_lock:
            expired = [key for key, expires_at in _used_states.items() if expires_at <= now]
            for key in expired:
                _used_states.pop(key, None)
            if payload["state"] in _used_states:
                raise OIDCError("OIDC_STATE_REPLAYED", "登录状态已使用，请重新发起登录。", 400)
            _used_states[payload["state"]] = min(
                now + STATE_TTL_SECONDS, float(payload["issued_at"]) + STATE_TTL_SECONDS + CLOCK_LEEWAY_SECONDS
            )
    return payload


def default_redirect_uri(request_base_url: str, settings: Optional[Settings] = None) -> str:
    current = settings or get_settings()
    prefix = (current.api_prefix or "/api/v1").rstrip("/")
    if not prefix.startswith("/"):
        prefix = "/" + prefix
    return f"{request_base_url.rstrip('/')}{prefix}/auth/oidc/callback"


def resolve_redirect_uri(request_base_url: str, settings: Optional[Settings] = None) -> str:
    current = settings or get_settings()
    configured = (current.oidc_redirect_uri or "").strip()
    return configured or default_redirect_uri(request_base_url, current)


def start_login(
    redirect_uri: str,
    return_to: Optional[str] = None,
    settings: Optional[Settings] = None,
) -> Tuple[str, str]:
    current = settings or get_settings()
    _require_configured(current)
    metadata = get_discovery(current)
    payload = {
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "code_verifier": secrets.token_urlsafe(64),
        "redirect_uri": redirect_uri,
        "issued_at": int(time.time()),
        "return_to": safe_return_to(return_to),
    }
    cookie_value = _encode_state_cookie(payload, current)
    params = [
        ("response_type", "code"),
        ("client_id", (current.oidc_client_id or "").strip()),
        ("redirect_uri", redirect_uri),
        ("scope", (current.oidc_scopes or "openid profile email").strip()),
        ("state", payload["state"]),
        ("nonce", payload["nonce"]),
        ("code_challenge", pkce_challenge(payload["code_verifier"])),
        ("code_challenge_method", "S256"),
    ]
    endpoint = metadata["authorization_endpoint"]
    separator = "&" if "?" in endpoint else "?"
    authorize_url = endpoint + separator + urlencode(params)
    return authorize_url, cookie_value


def exchange_code(
    code: str,
    code_verifier: str,
    redirect_uri: str,
    settings: Optional[Settings] = None,
) -> str:
    current = settings or get_settings()
    _require_configured(current)
    if not isinstance(code, str) or not code.strip():
        raise OIDCError("OIDC_CODE_MISSING", "缺少授权码，请重新登录。", 400)
    metadata = get_discovery(current)
    endpoint = metadata["token_endpoint"]
    client_id = (current.oidc_client_id or "").strip()
    secret = current.oidc_client_secret or ""
    methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    data: Dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    headers: Dict[str, str] = {"Accept": "application/json"}
    if secret:
        if "client_secret_basic" in methods:
            credentials = f"{quote_plus(client_id)}:{quote_plus(secret)}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode("ascii")
        elif "client_secret_post" in methods:
            data["client_secret"] = secret
        else:
            raise OIDCError("OIDC_CLIENT_AUTH_UNSUPPORTED", "身份提供方不支持当前客户端认证方式。", 503)
    payload = _http_post_form(endpoint, data, headers)
    if not isinstance(payload, dict):
        raise OIDCError("OIDC_TOKEN_RESPONSE_INVALID", "身份提供方响应格式无效。", 503)
    id_token = payload.get("id_token")
    if not isinstance(id_token, str) or not id_token.strip():
        raise OIDCError("OIDC_ID_TOKEN_MISSING", "身份提供方未返回有效 ID Token。", 503)
    return id_token


def _get_jwks(jwks_uri: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not force_refresh:
        with _cache_lock:
            cached = _jwks_cache.get(jwks_uri)
        if cached is not None and now - cached[0] < JWKS_TTL_SECONDS:
            return cached[1]
    raw = _http_get_json(jwks_uri, purpose="JWKS")
    if not isinstance(raw, dict) or not isinstance(raw.get("keys"), list) or not raw["keys"]:
        raise OIDCError("OIDC_JWKS_INVALID", "身份提供方公钥集格式无效。", 503)
    keys = [item for item in raw["keys"] if isinstance(item, dict)]
    if not keys:
        raise OIDCError("OIDC_JWKS_INVALID", "身份提供方公钥集格式无效。", 503)
    jwks = dict(raw)
    jwks["keys"] = keys
    with _cache_lock:
        _jwks_cache[jwks_uri] = (time.time(), jwks)
    return jwks


def _candidate_keys(jwks: Dict[str, Any], kid: Optional[str], alg: str) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for jwk in jwks.get("keys") or []:
        if not isinstance(jwk, dict):
            continue
        if jwk.get("use") not in (None, "sig"):
            continue
        key_ops = jwk.get("key_ops")
        if isinstance(key_ops, list) and "verify" not in key_ops:
            continue
        if alg == "RS256" and jwk.get("kty") != "RSA":
            continue
        if alg == "ES256" and (jwk.get("kty") != "EC" or jwk.get("crv") != "P-256"):
            continue
        if kid is not None and jwk.get("kid") != kid:
            continue
        result.append(jwk)
    return result


def _key_from_jwk(jwk: Dict[str, Any], alg: str) -> Any:
    if alg == "RS256":
        return RSAAlgorithm.from_jwk(json.dumps(jwk))
    return ECAlgorithm.from_jwk(json.dumps(jwk))


def _decode_with_keys(
    id_token: str,
    keys: List[Dict[str, Any]],
    alg: str,
    settings: Settings,
    issuer: str,
) -> Dict[str, Any]:
    client_id = (settings.oidc_client_id or "").strip()
    options = {
        "require": ["exp", "iat", "sub", "aud", "iss"],
        "verify_signature": True,
        "verify_exp": True,
        "verify_nbf": True,
        "verify_iat": False,
        "verify_aud": True,
        "verify_iss": True,
    }
    last_error: Optional[Exception] = None
    for jwk in keys:
        try:
            key = _key_from_jwk(jwk, alg)
        except Exception:
            continue
        try:
            return jwt.decode(
                id_token,
                key,
                algorithms=[alg],
                audience=client_id,
                issuer=issuer,
                leeway=CLOCK_LEEWAY_SECONDS,
                options=options,
            )
        except jwt.ExpiredSignatureError:
            raise OIDCError("OIDC_ID_TOKEN_EXPIRED", "登录凭证已过期，请重新登录。", 401)
        except jwt.ImmatureSignatureError:
            raise OIDCError("OIDC_ID_TOKEN_NOT_YET_VALID", "登录凭证尚未生效，请重新登录。", 401)
        except jwt.InvalidIssuerError:
            raise OIDCError("OIDC_ID_TOKEN_ISSUER_MISMATCH", "登录凭证签发方不匹配。", 401)
        except jwt.InvalidAudienceError:
            raise OIDCError("OIDC_ID_TOKEN_AUDIENCE_MISMATCH", "登录凭证受众不匹配。", 401)
        except jwt.InvalidSignatureError as exc:
            last_error = exc
            continue
        except jwt.MissingRequiredClaimError:
            raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证缺少必要声明。", 401)
        except jwt.InvalidTokenError:
            raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证无效，请重新登录。", 401)
    if last_error is not None:
        raise OIDCError("OIDC_ID_TOKEN_SIGNATURE_INVALID", "登录凭证签名校验失败。", 401)
    raise OIDCError("OIDC_ID_TOKEN_KEY_NOT_FOUND", "未找到匹配的签名公钥。", 401)


def validate_id_token(
    id_token: str,
    expected_nonce: str,
    settings: Optional[Settings] = None,
) -> Dict[str, Any]:
    current = settings or get_settings()
    issuer = _require_configured(current)
    metadata = get_discovery(current)
    if not isinstance(id_token, str) or not id_token:
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证无效，请重新登录。", 401)
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.InvalidTokenError:
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证无效，请重新登录。", 401)
    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALLOWED_ID_TOKEN_ALGS:
        raise OIDCError("OIDC_ID_TOKEN_ALG_UNSUPPORTED", "登录凭证签名算法不被允许。", 401)
    kid = header.get("kid")
    if kid is not None and not isinstance(kid, str):
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证无效，请重新登录。", 401)
    jwks_uri = metadata["jwks_uri"]
    keys = _candidate_keys(_get_jwks(jwks_uri), kid, alg)
    if not keys:
        keys = _candidate_keys(_get_jwks(jwks_uri, force_refresh=True), kid, alg)
    if not keys:
        raise OIDCError("OIDC_ID_TOKEN_KEY_NOT_FOUND", "未找到匹配的签名公钥。", 401)
    claims = _decode_with_keys(id_token, keys, alg, current, issuer)

    client_id = (current.oidc_client_id or "").strip()
    aud = claims.get("aud")
    aud_list = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
    azp = claims.get("azp")
    if azp is not None and (not isinstance(azp, str) or azp != client_id):
        raise OIDCError("OIDC_ID_TOKEN_AZP_MISMATCH", "登录凭证授权方不匹配。", 401)
    if len(aud_list) > 1 and azp != client_id:
        raise OIDCError("OIDC_ID_TOKEN_AZP_REQUIRED", "登录凭证缺少授权方声明。", 401)

    nonce = claims.get("nonce")
    if (
        not isinstance(nonce, str)
        or not expected_nonce
        or not hmac.compare_digest(nonce.encode("utf-8"), expected_nonce.encode("utf-8"))
    ):
        raise OIDCError("OIDC_ID_TOKEN_NONCE_MISMATCH", "登录凭证 nonce 不匹配。", 401)

    issued_at = claims.get("iat")
    if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
        raise OIDCError("OIDC_ID_TOKEN_IAT_INVALID", "登录凭证签发时间无效。", 401)
    now = time.time()
    if issued_at > now + CLOCK_LEEWAY_SECONDS or now - issued_at > ID_TOKEN_MAX_AGE_SECONDS:
        raise OIDCError("OIDC_ID_TOKEN_IAT_INVALID", "登录凭证签发时间无效。", 401)

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证缺少用户标识。", 401)
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        raise OIDCError("OIDC_EMAIL_REQUIRED", "登录凭证缺少邮箱。", 401)
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise OIDCError("OIDC_EMAIL_INVALID", "登录凭证邮箱无效。", 401)
    if current.oidc_require_email_verified and claims.get("email_verified") is not True:
        raise OIDCError("OIDC_EMAIL_NOT_VERIFIED", "邮箱尚未验证，无法登录。", 403)
    return claims


def _claim_values(value: Any) -> List[str]:
    if isinstance(value, str):
        return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def is_admin_claim(claims: Dict[str, Any], settings: Optional[Settings] = None) -> bool:
    current = settings or get_settings()
    admin_role = (current.oidc_admin_role or "").strip()
    if not admin_role:
        return False
    values = set(_claim_values(claims.get("roles"))) | set(_claim_values(claims.get("groups")))
    return admin_role in values


def _display_name(claims: Dict[str, Any], email: str, issuer: str, subject: str) -> str:
    for key in ("name", "preferred_username"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
    local = email.split("@", 1)[0]
    local = re.sub(r"[^A-Za-z0-9._-]+", "", local) or "user"
    suffix = hashlib.sha256(f"{issuer}\x00{subject}".encode("utf-8")).hexdigest()[:6]
    return f"{local}-{suffix}"[:120]


def allowed_email_domain(email: str, settings: Optional[Settings] = None) -> bool:
    current = settings or get_settings()
    raw = current.oidc_allowed_domains or ""
    allowed = [item.strip().lower().lstrip("@") for item in raw.split(",") if item.strip()]
    if not allowed:
        return True
    if "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    return domain in allowed


def resolve_or_provision_user(
    db: DBSession,
    claims: Dict[str, Any],
    settings: Optional[Settings] = None,
) -> Tuple[User, str]:
    current = settings or get_settings()
    issuer = _require_configured(current)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证缺少用户标识。", 401)
    subject = subject.strip()
    if len(subject) > 255:
        raise OIDCError("OIDC_ID_TOKEN_INVALID", "登录凭证用户标识无效。", 401)
    email_raw = claims.get("email")
    if not isinstance(email_raw, str) or not email_raw.strip():
        raise OIDCError("OIDC_EMAIL_REQUIRED", "登录凭证缺少邮箱。", 401)
    email = email_raw.strip().lower()
    if not EMAIL_RE.match(email):
        raise OIDCError("OIDC_EMAIL_INVALID", "登录凭证邮箱无效。", 401)
    email_verified = claims.get("email_verified") is True
    if current.oidc_require_email_verified and not email_verified:
        raise OIDCError("OIDC_EMAIL_NOT_VERIFIED", "邮箱尚未验证，无法登录。", 403)
    if not allowed_email_domain(email, current):
        raise OIDCError("OIDC_DOMAIN_NOT_ALLOWED", "该邮箱域名不允许通过单点登录访问。", 403)

    existing = db.scalar(select(User).where(User.issuer == issuer, User.subject == subject))
    if existing is not None:
        if existing.status != "active":
            raise OIDCError("OIDC_USER_DISABLED", "账号已停用，请联系管理员。", 403)
        return existing, "existing"

    by_email = db.scalar(select(User).where(User.email == email))
    if by_email is not None:
        if by_email.status != "active":
            raise OIDCError("OIDC_USER_DISABLED", "账号已停用，请联系管理员。", 403)
        if (by_email.issuer or "").strip() or (by_email.subject or "").strip():
            raise OIDCError("OIDC_ACCOUNT_CONFLICT", "该邮箱已绑定其他登录身份，请联系管理员。", 409)
        if not email_verified:
            raise OIDCError("OIDC_EMAIL_NOT_VERIFIED", "邮箱尚未验证，无法绑定已有账号。", 403)
        by_email.issuer = issuer
        by_email.subject = subject
        by_email.policy_version = int(by_email.policy_version or 1) + 1
        db.flush()
        return by_email, "bound"

    if not current.oidc_auto_provision:
        raise OIDCError("OIDC_PROVISIONING_DISABLED", "账号尚未开通，请联系管理员。", 403)

    admin = is_admin_claim(claims, current)
    new_user = User(
        email=email,
        display_name=_display_name(claims, email, issuer, subject),
        password_hash=None,
        status="active",
        roles=["admin"] if admin else [],
        issuer=issuer,
        subject=subject,
        policy_version=1,
    )
    db.add(new_user)
    db.flush()
    # Reuse the seeded default company scope; never grant team/project or restricted scopes implicitly.
    from ..seed import ensure_default_company

    company = ensure_default_company(db)
    db.add(
        Membership(
            user_id=new_user.id,
            scope_id=company.id,
            role="employee",
            is_responsible=bool(admin),
        )
    )
    db.flush()
    return new_user, "created"


def landing_path(user: User, return_to: Optional[str] = None) -> str:
    safe = safe_return_to(return_to)
    if safe:
        return safe
    if "admin" in (user.roles or []):
        return "/"
    return "/portal"
