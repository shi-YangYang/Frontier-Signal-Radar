from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, OperationalError

from . import db as db_module
from .models import Grant, IdempotencyKey, Membership, ObjectACL

MAX_OPERATION_LENGTH = 80
IDEMPOTENCY_TTL_HOURS = 24
POLL_SECONDS = 0.05
WAIT_SECONDS = 3.0
STALE_PENDING_SECONDS = 60


def _aware(value: datetime, now: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_locked(exc: OperationalError) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _sleep(attempt: int) -> None:
    time.sleep(0.05 + 0.02 * attempt)


def policy_token(db, user) -> str:
    """Namespace idempotency records by policy_version and current access state.

    policy_version is the primary invalidation key. The access digest is a safety net
    for membership/role/grant edits that bypass the API paths which bump the version.
    """
    now = db_module.utcnow()
    memberships = sorted(
        (m.scope_id, m.role)
        for m in db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    )
    grants = []
    for grant in db.scalars(select(Grant).where(Grant.user_id == user.id)).all():
        until = grant.until
        if until is not None:
            until = _aware(until, now)
            if until <= now:
                continue
            until_text = until.isoformat()
        else:
            until_text = ""
        grants.append((grant.scope_id, grant.action, grant.effect, until_text))
    grants.sort()
    acls = sorted(
        (acl.object_type, acl.object_id, acl.effect)
        for acl in db.scalars(select(ObjectACL).where(ObjectACL.user_id == user.id)).all()
    )
    snapshot = json.dumps(
        {
            "roles": sorted(user.roles or []),
            "status": user.status,
            "memberships": memberships,
            "grants": grants,
            "acls": acls,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:12]
    return f"pv{int(user.policy_version or 1)}-{digest}"


def compose_operation(base: str, token: str) -> str:
    candidate = f"{base}:{token}"
    if len(candidate) <= MAX_OPERATION_LENGTH:
        return candidate
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:40]
    return f"op:{digest}:{token}"


def request_operation(method: str, path: str, token: str) -> str:
    raw = f"http:{method}:{path}"
    if len(raw) + 1 + len(token) <= MAX_OPERATION_LENGTH:
        base = raw
    else:
        base = f"http:{method}:{hashlib.sha256(path.encode('utf-8')).hexdigest()[:40]}"
    return compose_operation(base, token)


def _lookup(db, user_id: str, operation: str, key: str):
    return db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.operation == operation,
            IdempotencyKey.key == key,
        )
    )


def reserve_idempotency(user_id: str, operation: str, key: str, body_hash: str) -> Dict[str, Any]:
    """Atomically reserve (user, operation, key) before the business handler runs."""
    for attempt in range(8):
        db = db_module.SessionLocal()
        try:
            now = db_module.utcnow()
            existing = _lookup(db, user_id, operation, key)
            if existing is not None:
                expires = _aware(existing.expires_at, now)
                if expires <= now:
                    db.delete(existing)
                    db.commit()
                    continue
                if existing.body_hash != body_hash:
                    return {"state": "conflict"}
                if int(existing.response_code or 0) > 0:
                    return {
                        "state": "replay",
                        "status_code": int(existing.response_code),
                        "payload": existing.response,
                    }
                created = _aware(existing.created_at, now) if existing.created_at is not None else now
                if (now - created).total_seconds() > STALE_PENDING_SECONDS:
                    db.delete(existing)
                    db.commit()
                    continue
                return {"state": "pending"}
            db.add(
                IdempotencyKey(
                    user_id=user_id,
                    operation=operation,
                    key=key,
                    body_hash=body_hash,
                    response_code=0,
                    response={},
                    expires_at=now + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
                )
            )
            try:
                db.commit()
                return {"state": "reserved"}
            except IntegrityError:
                db.rollback()
                continue
        except OperationalError as exc:
            db.rollback()
            if not _is_locked(exc) or attempt >= 7:
                raise
            _sleep(attempt)
        finally:
            db.close()
    return {"state": "pending"}


def inspect_idempotency(user_id: str, operation: str, key: str, body_hash: str) -> Dict[str, Any]:
    db = db_module.SessionLocal()
    try:
        now = db_module.utcnow()
        existing = _lookup(db, user_id, operation, key)
        if existing is None:
            return {"state": "missing"}
        expires = _aware(existing.expires_at, now)
        if expires <= now:
            return {"state": "missing"}
        if existing.body_hash != body_hash:
            return {"state": "conflict"}
        if int(existing.response_code or 0) > 0:
            return {
                "state": "replay",
                "status_code": int(existing.response_code),
                "payload": existing.response,
            }
        created = _aware(existing.created_at, now) if existing.created_at is not None else now
        if (now - created).total_seconds() > STALE_PENDING_SECONDS:
            return {"state": "stale"}
        return {"state": "pending"}
    except OperationalError as exc:
        if _is_locked(exc):
            return {"state": "pending"}
        raise
    finally:
        db.close()


def complete_idempotency(
    user_id: str,
    operation: str,
    key: str,
    body_hash: str,
    status_code: int,
    payload: Any,
) -> bool:
    for attempt in range(8):
        db = db_module.SessionLocal()
        try:
            existing = _lookup(db, user_id, operation, key)
            if existing is None or existing.body_hash != body_hash:
                return False
            if int(existing.response_code or 0) > 0:
                return False
            existing.response_code = status_code
            existing.response = payload
            existing.expires_at = db_module.utcnow() + timedelta(hours=IDEMPOTENCY_TTL_HOURS)
            db.commit()
            return True
        except OperationalError as exc:
            db.rollback()
            if not _is_locked(exc) or attempt >= 7:
                raise
            _sleep(attempt)
        finally:
            db.close()
    return False


def release_idempotency(user_id: str, operation: str, key: str, body_hash: str) -> None:
    """Delete only our own pending placeholder; never remove a completed record."""
    for attempt in range(8):
        db = db_module.SessionLocal()
        try:
            db.execute(
                delete(IdempotencyKey).where(
                    IdempotencyKey.user_id == user_id,
                    IdempotencyKey.operation == operation,
                    IdempotencyKey.key == key,
                    IdempotencyKey.body_hash == body_hash,
                    IdempotencyKey.response_code == 0,
                )
            )
            db.commit()
            return
        except OperationalError as exc:
            db.rollback()
            if not _is_locked(exc) or attempt >= 7:
                raise
            _sleep(attempt)
        finally:
            db.close()
