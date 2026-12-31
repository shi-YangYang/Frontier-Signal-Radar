from __future__ import annotations

from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import body_dict, iso, wrap
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import PollRun, Post, Scope, Source
from ..policy import can_action, readable_condition
from ..security import ApiError, get_current_user
from ..serializers import post_dict
from ..services import source_catalog
from ..services.polling import poll_sources_sync

router = APIRouter()


def _company_scope(db: DBSession) -> Optional[Scope]:
    scope = db.get(Scope, "company")
    if scope is not None:
        return scope
    return db.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))


def _environment() -> dict:
    settings = get_settings()
    name = settings.env or "development"
    label = {"development": "开发环境", "production": "生产环境", "test": "测试环境"}.get(name, name)
    return {"name": name, "label": label, "isProduction": name == "production"}


def _can_trigger_poll(db: DBSession, user, company: Optional[Scope]) -> bool:
    if "admin" in (user.roles or []):
        return True
    return bool(company is not None and can_action(db, user, company.id, "source:manage"))


def _source_brief(source: Source) -> dict:
    config = source.config if isinstance(source.config, dict) else {}
    return {
        "id": source.id,
        "name": source.name,
        "channel": config.get("channel"),
        "category": config.get("category"),
    }


def _poll_run_dict(run: PollRun, source: Optional[Source]) -> dict:
    counts = run.counts if isinstance(run.counts, dict) else {}
    return {
        "id": run.id,
        "status": run.status,
        "error": (run.error or "")[:300] or None,
        "counts": counts,
        "fetched": counts.get("fetched", 0),
        "createdPosts": counts.get("createdPosts", 0),
        "rejectedByQuality": counts.get("rejectedByQuality", 0),
        "historical": bool(counts.get("historical")),
        "startedAt": iso(run.created_at),
        "finishedAt": iso(run.finished_at),
        "source": _source_brief(source) if source is not None else {"id": run.source_id, "name": "已移除来源"},
    }


@router.get("/polling/overview")
def polling_overview(
    request: Request,
    limit: int = 30,
    messageLimit: int = 30,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = max(1, min(int(limit or 30), 100))
    message_limit = max(1, min(int(messageLimit or 30), 100))
    sources = db.scalars(select(Source).where(readable_condition(Source, db, user))).all()
    source_map = {source.id: source for source in sources}
    source_ids = list(source_map)

    state_counts: dict[str, int] = {}
    for source in sources:
        state_counts[source.state] = state_counts.get(source.state, 0) + 1

    total_messages = 0
    today_messages = 0
    last_message_at = None
    recent_messages = []
    recent_polls = []
    last_poll_at = None
    last_success_at = None
    if source_ids:
        total_messages = int(
            db.scalar(select(func.count(Post.id)).where(Post.source_id.in_(source_ids), Post.status == "active")) or 0
        )
        cutoff = utcnow() - timedelta(hours=24)
        today_messages = int(
            db.scalar(
                select(func.count(Post.id)).where(
                    Post.source_id.in_(source_ids), Post.status == "active", Post.observed_at >= cutoff
                )
            )
            or 0
        )
        recent_posts = db.scalars(
            select(Post)
            .where(Post.source_id.in_(source_ids), Post.status == "active")
            .order_by(Post.observed_at.desc(), Post.created_at.desc())
            .limit(message_limit)
        ).all()
        for post in recent_posts:
            item = post_dict(db, post)
            item["summary"] = (item.get("summary") or "")[:360]
            recent_messages.append(item)
        if recent_posts:
            last_message_at = iso(recent_posts[0].observed_at)
        recent_runs = db.scalars(
            select(PollRun)
            .where(PollRun.source_id.in_(source_ids))
            .order_by(PollRun.created_at.desc())
            .limit(limit_value)
        ).all()
        recent_polls = [_poll_run_dict(run, source_map.get(run.source_id or "")) for run in recent_runs]
        if recent_runs:
            last_poll_at = iso(recent_runs[0].finished_at or recent_runs[0].created_at)
        latest_success = db.scalar(
            select(PollRun)
            .where(PollRun.source_id.in_(source_ids), PollRun.status == "succeeded")
            .order_by(PollRun.finished_at.desc(), PollRun.created_at.desc())
            .limit(1)
        )
        if latest_success is not None:
            last_success_at = iso(latest_success.finished_at or latest_success.created_at)

    company = _company_scope(db)
    return wrap(
        {
            "environment": _environment(),
            "canRun": _can_trigger_poll(db, user, company),
            "companyId": company.id if company is not None else None,
            "summary": {
                "sourcesTotal": len(sources),
                "sourcesActive": state_counts.get("active", 0),
                "sourcesPaused": state_counts.get("paused", 0),
                "sourcesError": state_counts.get("error", 0),
                "messagesTotal": total_messages,
                "messagesToday": today_messages,
                "lastMessageAt": last_message_at,
                "lastPollAt": last_poll_at,
                "lastSuccessAt": last_success_at,
            },
            "recentPolls": recent_polls,
            "recentMessages": recent_messages,
        },
        request,
    )


@router.post("/polling/run")
def polling_run(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    try:
        requested = int(data.get("limit", 2))
    except (TypeError, ValueError):
        requested = 2
    limit = max(1, min(requested, 5))
    company = _company_scope(db)
    if company is None:
        raise ApiError(409, "SCOPE_REQUIRED", "尚未初始化组织范围，请先创建管理员或运行种子数据。")
    if not _can_trigger_poll(db, user, company):
        raise ApiError(403, "FORBIDDEN", "只有管理员或来源管理者可以触发轮询。")

    catalog_result = source_catalog.ensure_default_catalog(db, scope_id=company.id) or {}
    outcome = poll_sources_sync(
        scope_id=company.id,
        limit=limit,
        respect_interval=False,
        force=True,
    )
    return wrap(
        {
            "environment": _environment(),
            "companyId": company.id,
            "catalogImported": int(catalog_result.get("imported") or 0),
            "polled": outcome.get("count", 0),
            "results": outcome.get("results", []),
        },
        request,
    )
