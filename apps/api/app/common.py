from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, List, Optional, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from .audit import audit
from .db import utcnow
from .models import Scope, User
from .security import ApiError, ok, run_idempotent


def body_dict(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "请求体必须是 JSON 对象。",
            [{"field": "body", "message": "请求体必须是 JSON 对象。", "code": "type_error"}],
        )
    return payload


def pick(data: dict, *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def has(data: dict, *keys: str) -> bool:
    return any(k in data for k in keys)


def validation_error(field: str, message: str, code: str = "invalid") -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message, [{"field": field, "message": message, "code": code}])


def require_text(data: dict, key: str, label: Optional[str] = None, max_len: Optional[int] = None) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise validation_error(key, f"{label or key} 不能为空。", "required")
    value = value.strip()
    if max_len is not None and len(value) > max_len:
        raise validation_error(key, f"{label or key} 长度不能超过 {max_len}。", "too_long")
    return value


def optional_text(data: dict, *keys: str, default: Optional[str] = None, max_len: Optional[int] = None) -> Optional[str]:
    value = pick(data, *keys)
    if value is None:
        return default
    if not isinstance(value, str):
        raise validation_error(keys[0], "必须是字符串。", "type_error")
    value = value.strip()
    if max_len is not None and len(value) > max_len:
        raise validation_error(keys[0], f"长度不能超过 {max_len}。", "too_long")
    return value


def parse_dt(value: Any, field: str = "at", *, required: bool = False) -> Optional[datetime]:
    if value is None or value == "":
        if required:
            raise validation_error(field, "时间不能为空。", "required")
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except Exception:
            raise validation_error(field, "时间格式无效，请使用 ISO 8601。", "format")
    else:
        raise validation_error(field, "时间格式无效。", "format")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return default


def parse_int(value: Any, field: str, *, default: Optional[int] = None, minimum: Optional[int] = None, maximum: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except Exception:
        raise validation_error(field, "必须是整数。", "type_error")
    if minimum is not None and number < minimum:
        raise validation_error(field, f"不能小于 {minimum}。", "too_small")
    if maximum is not None and number > maximum:
        number = maximum
    return number


def limit_param(limit: Any, default: int = 30, maximum: int = 100) -> int:
    value = parse_int(limit, "limit", default=default, minimum=1, maximum=maximum)
    return value or default


def encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: Optional[str]) -> Optional[dict]:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("cursor")
        return data
    except Exception:
        raise ApiError(422, "INVALID_CURSOR", "分页游标无效，请重新加载列表。")


def trace_id(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    return getattr(request.state, "trace_id", None)


def client_ip(request: Optional[Request]) -> Optional[str]:
    if request is None or request.client is None:
        return None
    return request.client.host


def audit_event(
    db: DBSession,
    request: Optional[Request],
    user: Optional[User],
    action: str,
    object_type: str,
    object_id: str,
    *,
    scope_id: Optional[str] = None,
    diff: Optional[dict] = None,
    result: str = "ok",
    actor_id: Optional[str] = None,
) -> None:
    audit(
        db,
        actor_id=actor_id if actor_id is not None else (user.id if user else None),
        action=action,
        object_type=object_type,
        object_id=str(object_id),
        scope_id=scope_id,
        result=result,
        diff=diff or {},
        trace_id=trace_id(request),
        ip=client_ip(request),
    )


def idempotent(
    db: DBSession,
    user: User,
    request: Request,
    operation: str,
    payload: Any,
    handler: Callable[[], Tuple[dict, int]],
) -> JSONResponse:
    payload, status_code = run_idempotent(
        db,
        user_id=user.id,
        request=request,
        operation=operation,
        body=payload,
        handler=handler,
    )
    return JSONResponse(status_code=status_code, content=payload)


def wrap(data: Any, request: Request, next_cursor: Optional[str] = None) -> dict:
    return ok(data, request, next_cursor=next_cursor)


def query_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def scope_or_404(db: DBSession, scope_id: Optional[str]) -> Optional[Scope]:
    if not scope_id:
        return None
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return scope


def unique_list(values: Iterable[Any]) -> List[Any]:
    seen = set()
    out = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def user_scope_ids(db: DBSession, user: User) -> set:
    from .policy import visible_scope_ids

    return visible_scope_ids(db, user)


def personal_scope(db: DBSession, user: User) -> Scope:
    scope = db.scalar(select(Scope).where(Scope.kind == "personal", Scope.owner_id == user.id))
    if scope is None:
        scope = Scope(
            id=f"personal-{user.id}",
            name=f"{user.display_name} 的个人空间",
            kind="personal",
            owner_id=user.id,
            description="个人收藏、历史与私有快照",
        )
        db.add(scope)
        db.flush()
    return scope


def get_or_create_in_app_channel(db: DBSession, scope_id: str):
    from .models import Channel

    channel = db.scalar(
        select(Channel).where(Channel.scope_id == scope_id, Channel.kind == "in_app", Channel.enabled == True)  # noqa: E712
    )
    if channel is None:
        channel = Channel(
            kind="in_app",
            name="站内通知",
            scope_id=scope_id,
            enabled=True,
            approved=True,
            config={"channel": "in_app"},
        )
        db.add(channel)
        db.flush()
    return channel


def found_or_404(row: Any, message: str = "内容不可用或无权访问。"):
    if row is None:
        raise ApiError(404, "NOT_FOUND", message)
    return row


def mask_value(value: Any, depth: int = 0) -> Any:
    """Mask secrets recursively for API responses and audit diffs."""
    if depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            low = str(key).lower()
            if any(word in low for word in ("secret", "password", "token", "webhook", "authorization", "cookie", "api_key", "apikey", "private_key")):
                out[key] = "[redacted]"
            else:
                out[key] = mask_value(item, depth + 1)
        return out
    if isinstance(value, list):
        return [mask_value(v, depth + 1) for v in value[:50]]
    if isinstance(value, str) and len(value) > 500:
        return value[:500]
    return value
