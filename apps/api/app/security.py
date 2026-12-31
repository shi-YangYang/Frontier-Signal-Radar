from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from datetime import timedelta
from typing import Any, Callable, Optional, Tuple

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from .config import get_settings
from .db import get_db, utcnow
from .models import Session as SessionModel
from .models import User

SESSION_COOKIE = "fsr_session"
CSRF_COOKIE = "fsr_csrf"
CSRF_HEADER = "X-CSRF-Token"


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        field_errors: Optional[list] = None,
        retryable: bool = False,
        **extra: Any,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field_errors = field_errors or []
        self.retryable = retryable
        self.extra = extra


def error_body(err: ApiError, trace_id: Optional[str] = None) -> dict:
    body = {
        "error": {
            "code": err.code,
            "message": err.message,
            "fieldErrors": err.field_errors,
            "traceId": trace_id or getattr(err, "trace_id", None) or secrets.token_hex(8),
            "retryable": err.retryable,
        }
    }
    body["error"].update(err.extra)
    return body


def ok(data: Any, request: Optional[Request] = None, next_cursor: Optional[str] = None) -> dict:
    trace_id = getattr(getattr(request, "state", None), "trace_id", None) if request else None
    return {
        "data": data,
        "meta": {
            "traceId": trace_id or secrets.token_hex(8),
            "asOf": utcnow().isoformat(),
            "nextCursor": next_cursor,
        },
    }


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    if hasattr(hashlib, "scrypt"):
        derived = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
        return "scrypt$" + salt.hex() + "$" + derived.hex()
    # Python builds linked against LibreSSL (notably macOS system Python 3.9) do not
    # expose hashlib.scrypt. Keep a strong, explicitly versioned PBKDF2 fallback.
    iterations = 310_000
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations, dklen=32)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        scheme, rest = stored.split("$", 1)
        if scheme == "scrypt":
            salt_hex, digest_hex = rest.split("$", 1)
            if not hasattr(hashlib, "scrypt"):
                return False
            derived = hashlib.scrypt(
                password.encode(), salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1, dklen=32
            )
            return hmac.compare_digest(derived.hex(), digest_hex)
        if scheme == "pbkdf2_sha256":
            iterations_text, salt_hex, digest_hex = rest.split("$", 2)
            derived = hashlib.pbkdf2_hmac(
                "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations_text), dklen=32
            )
            return hmac.compare_digest(derived.hex(), digest_hex)
        return False
    except Exception:
        return False


def token_hash(token: str) -> str:
    settings = get_settings()
    return hmac.new(settings.secret_key.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def create_session(db: DBSession, user: User) -> Tuple[SessionModel, str]:
    settings = get_settings()
    raw_token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = utcnow()
    row = SessionModel(
        user_id=user.id,
        token_hash=token_hash(raw_token),
        csrf_token=csrf,
        expires_at=now + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(row)
    user.last_login_at = now
    db.commit()
    db.refresh(row)
    return row, raw_token


def revoke_sessions(
    db: DBSession,
    user_id: str,
    except_id: Optional[str] = None,
    *,
    commit: bool = False,
) -> int:
    rows = db.scalars(select(SessionModel).where(SessionModel.user_id == user_id)).all()
    now = utcnow()
    revoked = 0
    for row in rows:
        if row.revoked_at is None and (except_id is None or row.id != except_id):
            row.revoked_at = now
            revoked += 1
    if commit:
        db.commit()
    else:
        db.flush()
    return revoked


def revoke_all_sessions(db: DBSession, user_id: str, *, commit: bool = False) -> int:
    return revoke_sessions(db, user_id, commit=commit)


def lookup_session(db: DBSession, raw_token: Optional[str]) -> Optional[Tuple[SessionModel, User]]:
    if not raw_token:
        return None
    row = db.scalar(select(SessionModel).where(SessionModel.token_hash == token_hash(raw_token)))
    if row is None or row.revoked_at is not None:
        return None
    expires = row.expires_at
    now = utcnow()
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=now.tzinfo)
    if expires <= now:
        return None
    user = db.get(User, row.user_id)
    if user is None or user.status != "active":
        return None
    return row, user


def get_current_user(request: Request, db: DBSession = Depends(get_db)) -> User:
    raw_token = request.cookies.get(SESSION_COOKIE)
    auth_header = request.headers.get("authorization", "")
    if not raw_token and auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    found = lookup_session(db, raw_token)
    if found is None:
        raise ApiError(401, "UNAUTHORIZED", "请先登录。")
    row, user = found
    request.state.session = row
    request.state.user = user
    return user


def require_global_role(*roles: str) -> Callable:
    def dep(user: User = Depends(get_current_user)) -> User:
        if not set(roles).intersection(set(user.roles or [])):
            raise ApiError(403, "FORBIDDEN", "需要管理员权限。")
        return user

    return dep


def verify_csrf(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise ApiError(403, "CSRF_FAILED", "请求校验失败，请刷新后重试。")


# Simple in-process login rate limiter (per IP + email).
_login_attempts: dict = {}
LOGIN_WINDOW_SECONDS = 60
LOGIN_MAX_ATTEMPTS = 10


def check_login_rate(key: str) -> None:
    now = time.time()
    bucket = [t for t in _login_attempts.get(key, []) if now - t < LOGIN_WINDOW_SECONDS]
    if len(bucket) >= LOGIN_MAX_ATTEMPTS:
        raise ApiError(429, "RATE_LIMITED", "尝试过于频繁，请稍后再试。", retryable=True)
    bucket.append(now)
    _login_attempts[key] = bucket


def clear_login_rate(key: str) -> None:
    _login_attempts.pop(key, None)


def set_session_cookies(
    response,
    token: str,
    csrf: str,
    max_age: int,
    *,
    db: Optional[DBSession] = None,
    secure: Optional[bool] = None,
) -> None:
    if secure is None:
        if db is not None:
            from .services.runtime_policy import session_cookie_secure

            secure = session_cookie_secure(db)
        else:
            secure = get_settings().env == "production"
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=secure, max_age=max_age, path="/")
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=secure, max_age=max_age, path="/")


def clear_session_cookies(
    response,
    *,
    db: Optional[DBSession] = None,
    secure: Optional[bool] = None,
) -> None:
    if secure is None:
        if db is not None:
            from .services.runtime_policy import session_cookie_secure

            secure = session_cookie_secure(db)
        else:
            secure = get_settings().env == "production"
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure)
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure)


def hash_body(body: Any) -> str:
    import json

    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def run_idempotent(
    db: DBSession,
    *,
    user_id: str,
    request: Request,
    operation: str,
    body: Any,
    handler: Callable[[], Tuple[Any, int]],
) -> Tuple[Any, int]:
    from .idempotency import compose_operation, policy_token
    from .models import IdempotencyKey

    key = request.headers.get("Idempotency-Key")
    if not key:
        return handler()
    owner = db.get(User, user_id)
    token = policy_token(db, owner) if owner is not None else "pv1"
    operation = compose_operation(operation, token)
    digest = hash_body(body)
    now = utcnow()
    existing = db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.operation == operation,
            IdempotencyKey.key == key,
        )
    )
    if existing is not None:
        expires = existing.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=now.tzinfo)
        if expires > now:
            if existing.body_hash != digest:
                raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "幂等键已用于不同请求。")
            if int(existing.response_code or 0) > 0:
                return existing.response, existing.response_code
    payload, status_code = handler()
    record = existing or IdempotencyKey(
        user_id=user_id,
        operation=operation,
        key=key,
        body_hash=digest,
        response_code=status_code,
        response=payload if isinstance(payload, dict) else {"data": payload},
        expires_at=now + timedelta(hours=24),
    )
    record.body_hash = digest
    record.response_code = status_code
    record.response = payload if isinstance(payload, dict) else {"data": payload}
    record.expires_at = now + timedelta(hours=24)
    db.add(record)
    db.commit()
    return payload, status_code


def safe_filename(value: str) -> str:
    return "".join(c for c in value if c.isalnum() or c in "-_.")[:120] or "export"


def csrf_token_for_request(request: Request) -> str:
    return request.cookies.get(CSRF_COOKIE, "")
