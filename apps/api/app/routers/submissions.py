from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    idempotent,
    iso,
    limit_param,
    optional_text,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..db import get_db
from ..models import Scope, Submission
from ..policy import can_action, can_read, readable_condition, user_memberships
from ..security import ApiError, get_current_user
from ..services.collect import canonical_url

router = APIRouter()


def _submission_dict(row: Submission) -> dict:
    return {
        "id": row.id,
        "url": row.url,
        "title": row.title,
        "reason": row.reason,
        "channel": row.channel,
        "scopeId": row.scope_id,
        "classification": row.classification,
        "status": row.status,
        "linkedEventId": row.linked_event_id,
        "duplicateOf": row.duplicate_of,
        "createdAt": iso(row.created_at),
        "updatedAt": iso(row.updated_at),
    }


@router.get("/submissions")
def list_submissions(
    request: Request,
    scopeId: Optional[str] = None,
    limit: int = 50,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=50)
    all_roles = set(user.roles or []) | {m.role for m in user_memberships(db, user.id)}
    is_ops = bool(all_roles & {"admin", "auditor", "reviewer"})
    stmt = select(Submission).where(readable_condition(Submission, db, user)).order_by(Submission.created_at.desc())
    if not is_ops:
        stmt = stmt.where(Submission.user_id == user.id)
    if scopeId:
        stmt = stmt.where(Submission.scope_id == scopeId)
    rows = list(db.scalars(stmt).all())
    return wrap({"items": [_submission_dict(r) for r in rows[:limit_value]], "total": len(rows)}, request)


@router.post("/submissions")
def create_submission(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    url = require_text(data, "url", "链接", 1024)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise validation_error("url", "仅支持 http/https 链接。", "format")
    title = require_text(data, "title", "标题", 500)
    reason = require_text(data, "reason", "提交理由", 2000)
    scope_id = pick(data, "scopeId", "scope_id")
    if not scope_id:
        for membership in user_memberships(db, user.id):
            if can_action(db, user, membership.scope_id, "submit"):
                scope_id = membership.scope_id
                break
        if not scope_id:
            scope_id = "company"
    scope = db.get(Scope, str(scope_id))
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in ("internal", "restricted"):
        raise validation_error("classification", "classification 无效。", "invalid")
    if not can_read(db, user, scope_id=scope.id, classification=classification):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_action(db, user, scope.id, "submit"):
        raise ApiError(403, "FORBIDDEN", "没有向该范围提交情报的权限。")
    channel = optional_text(data, "channel", max_len=80)
    normalized = canonical_url(url)

    def handler():
        duplicate = db.scalar(
            select(Submission).where(
                Submission.scope_id == scope.id,
                Submission.url == normalized,
            ).order_by(Submission.created_at.asc()).limit(1)
        )
        row = Submission(
            user_id=user.id, url=normalized, title=title, reason=reason, channel=channel,
            scope_id=scope.id, classification=classification, status="pending",
            duplicate_of=duplicate.id if duplicate is not None else None,
        )
        db.add(row)
        db.flush()
        audit_event(db, request, user, "submission.create", "submission", row.id, scope_id=scope.id, diff={"channel": channel, "hasDuplicate": duplicate is not None, "classification": classification})
        db.commit()
        return wrap(_submission_dict(row), request), 201

    return idempotent(db, user, request, "submission.create", data, handler)
