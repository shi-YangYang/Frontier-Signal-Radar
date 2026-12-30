from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session as DBSession

from .models import AuditLog

SENSITIVE_KEYS = {
    "password",
    "password_hash",
    "token",
    "secret",
    "webhook",
    "cookie",
    "authorization",
    "api_key",
    "credential",
    "question",
    "body",
    "content",
    "text",
    "quote",
    "raw",
    "description",
    "sections",
    "conclusion",
    "summary",
    "headline",
    "title",
    "answer",
    "short_answer",
    "shortanswer",
    "basis",
    "citations",
    "payload",
    "items",
    "note",
    "blocked_reason",
    "blockedreason",
    "requestbody",
    "request_body",
}


def sanitize(value: Any, depth: int = 0) -> Any:
    """Remove secrets and private content from audit payloads."""
    if depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in SENSITIVE_KEYS or any(s in str(k).lower() for s in ("secret", "password", "token", "webhook", "cookie")):
                out[k] = "[redacted]"
            else:
                out[k] = sanitize(v, depth + 1)
        return out
    if isinstance(value, list):
        return [sanitize(v, depth + 1) for v in value[:50]]
    if isinstance(value, str):
        return value[:300]
    return value


def audit(
    db: DBSession,
    *,
    actor_id: Optional[str],
    action: str,
    object_type: str,
    object_id: str,
    scope_id: Optional[str] = None,
    result: str = "ok",
    diff: Optional[dict] = None,
    trace_id: Optional[str] = None,
    ip: Optional[str] = None,
) -> AuditLog:
    row = AuditLog(
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        scope_id=scope_id,
        result=result,
        diff=sanitize(diff or {}),
        trace_id=trace_id,
        ip=ip,
    )
    db.add(row)
    return row
