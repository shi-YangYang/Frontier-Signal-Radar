from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import iso, limit_param, validation_error, wrap
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import (
    AnalysisRun,
    AuditLog,
    Backup,
    Channel,
    Delivery,
    Event,
    Evidence,
    Job,
    Post,
    Report,
    Review,
    Scope,
    Source,
    Task,
    User,
)
from ..security import require_global_role
from ..services import ai

router = APIRouter()
ops_dependency = require_global_role("admin", "auditor")

DEFAULT_DELIVERY_STATES = ["failed", "retry_wait", "dead", "unknown"]
DELIVERY_STATES = ["pending", "scheduled", "delivered", "failed", "unknown", "dead", "cancelled", "retry_wait"]
JOB_STATUSES = ["queued", "running", "succeeded", "failed", "cancelled"]

_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://[^\s\"'<>]+")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_KEYWORD_TOKEN_RE = re.compile(r"(?i)\b(?:webhook|secret|token|api[_-]?key|apikey|password|credential)[-_:=][A-Za-z0-9._\-]{4,}")
_SECRET_PAIR_RE = re.compile(r"(?i)\b(token|secret|webhook|api[_-]?key|apikey|password|passwd|authorization|credential|signature)\b\s*[:=]\s*([^\s,;\"']+)")
_SECRET_WORD_RE = re.compile(r"(?i)\b(?:webhook|secret|token|api[_-]?key|apikey|password|passwd|authorization|credential|signature)\b")
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{24,}")


def _parse_states(state: Optional[str]) -> List[str]:
    if state is None or not str(state).strip():
        return list(DEFAULT_DELIVERY_STATES)
    states: List[str] = []
    for part in str(state).split(","):
        value = part.strip()
        if not value:
            continue
        if len(value) > 24:
            raise validation_error("state", "state 过滤值过长。", "too_long")
        if value not in states:
            states.append(value)
    if not states:
        return list(DEFAULT_DELIVERY_STATES)
    if len(states) > 20:
        raise validation_error("state", "state 过滤值过多。", "too_many")
    return states


def _sanitize_error(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    original_len = len(text)
    text = _URL_RE.sub("[redacted-url]", text)
    text = _BEARER_RE.sub("Bearer [redacted]", text)
    text = _KEYWORD_TOKEN_RE.sub("[redacted]", text)
    text = _SECRET_PAIR_RE.sub(lambda match: f"{match.group(1)}=[redacted]", text)
    text = _SECRET_WORD_RE.sub("[redacted]", text)
    text = _LONG_TOKEN_RE.sub("[redacted]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 200:
        text = text[:199] + "…"
    elif original_len > 200:
        text = text[:199] + "…"
    return text


def _delivery_target_key(delivery: Delivery, channel: Optional[Channel]) -> str:
    if channel is not None:
        return f"channel:{channel.id}"
    if delivery.recipient_user_id:
        return f"user:{delivery.recipient_user_id}"
    if delivery.event_id:
        return f"event:{delivery.event_id}"
    return "unknown"


def _ops_delivery_dict(delivery: Delivery, channel: Optional[Channel]) -> dict:
    return {
        "id": delivery.id,
        "state": delivery.state,
        "kind": delivery.kind,
        "mode": delivery.mode,
        "targetKey": _delivery_target_key(delivery, channel),
        "channelId": delivery.channel_id,
        "recipientUserId": delivery.recipient_user_id,
        "eventId": delivery.event_id,
        "attemptCount": int(delivery.attempt_count or 0),
        "lastError": _sanitize_error(delivery.last_error),
        "nextAttemptAt": iso(delivery.next_attempt_at),
        "createdAt": iso(delivery.created_at),
        "updatedAt": iso(delivery.updated_at),
        "deliveredAt": iso(delivery.delivered_at),
    }


@router.get("/ops/deliveries")
def ops_deliveries(
    request: Request,
    state: Optional[str] = None,
    limit: int = 50,
    user=Depends(ops_dependency),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=50)
    states = _parse_states(state)
    rows = db.scalars(
        select(Delivery)
        .where(Delivery.state.in_(states))
        .order_by(Delivery.created_at.desc(), Delivery.id.desc())
        .limit(limit_value)
    ).all()
    channel_ids = {row.channel_id for row in rows if row.channel_id}
    channels: Dict[str, Channel] = {}
    if channel_ids:
        channels = {
            channel.id: channel
            for channel in db.scalars(select(Channel).where(Channel.id.in_(channel_ids))).all()
        }
    items = [_ops_delivery_dict(row, channels.get(row.channel_id)) for row in rows]
    return wrap({"items": items, "total": len(items)}, request)


def _count_scalar(db: DBSession, statement) -> int:
    return int(db.scalar(statement) or 0)


def _group_counts(db: DBSession, model, column) -> Dict[str, int]:
    rows = db.execute(select(column, func.count()).select_from(model).group_by(column)).all()
    return {str(key): int(count) for key, count in rows if key is not None}


def _collect_metrics(db: DBSession) -> dict:
    now = utcnow()
    users_total = _count_scalar(db, select(func.count(User.id)))
    scopes_total = _count_scalar(db, select(func.count(Scope.id)))
    sources_total = _count_scalar(db, select(func.count(Source.id)))
    posts_total = _count_scalar(db, select(func.count(Post.id)))
    events_total = _count_scalar(db, select(func.count(Event.id)))
    evidence_total = _count_scalar(db, select(func.count(Evidence.id)))
    open_tasks = _count_scalar(
        db, select(func.count(Task.id)).where(Task.status.in_(["open", "in_progress", "blocked"]))
    )
    reports_total = _count_scalar(db, select(func.count(Report.id)))
    published_reports = _count_scalar(db, select(func.count(Report.id)).where(Report.status == "published"))
    reviews_pending = _count_scalar(db, select(func.count(Review.id)).where(Review.status == "pending"))
    audit_total = _count_scalar(db, select(func.count(AuditLog.id)))
    recent_cutoff = now - timedelta(hours=24)
    audits_recent = _count_scalar(
        db, select(func.count(AuditLog.id)).where(AuditLog.created_at >= recent_cutoff)
    )
    backup_total = _count_scalar(db, select(func.count(Backup.id)))
    backups_completed = _count_scalar(db, select(func.count(Backup.id)).where(Backup.status == "completed"))
    latest_backup = db.scalar(select(Backup).order_by(Backup.created_at.desc()).limit(1))

    source_state_counts = _group_counts(db, Source, Source.state)
    latest_source = db.scalar(
        select(Source)
        .where(Source.last_ok_at.is_not(None))
        .order_by(Source.last_ok_at.desc())
        .limit(1)
    )
    last_successful_source = (
        {
            "id": latest_source.id,
            "name": latest_source.name,
            "provider": latest_source.provider,
            "lastOkAt": iso(latest_source.last_ok_at),
        }
        if latest_source is not None
        else None
    )
    sources = {
        "total": sources_total,
        "active": source_state_counts.get("active", 0),
        "error": source_state_counts.get("error", 0),
        "paused": source_state_counts.get("paused", 0),
        "lastSuccessfulAt": last_successful_source["lastOkAt"] if last_successful_source else None,
        "lastSuccessfulSource": last_successful_source,
    }

    deliveries_by_state = {state: 0 for state in DELIVERY_STATES}
    for state, count in _group_counts(db, Delivery, Delivery.state).items():
        deliveries_by_state[state] = count
    deliveries_total = sum(deliveries_by_state.values())
    deliveries = {**deliveries_by_state, "total": deliveries_total, "byState": deliveries_by_state}

    jobs_by_state = {status: 0 for status in JOB_STATUSES}
    for status, count in _group_counts(db, Job, Job.status).items():
        jobs_by_state[status] = count
    jobs_total = sum(jobs_by_state.values())
    jobs = {**jobs_by_state, "total": jobs_total, "byState": jobs_by_state, "byStatus": jobs_by_state}

    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    usage_row = db.execute(
        select(
            func.coalesce(func.sum(AnalysisRun.tokens_in), 0),
            func.coalesce(func.sum(AnalysisRun.tokens_out), 0),
            func.coalesce(func.sum(AnalysisRun.cost_usd), 0.0),
            func.count(AnalysisRun.id),
        ).where(AnalysisRun.created_at >= day_start)
    ).one()
    tokens_in = int(usage_row[0] or 0)
    tokens_out = int(usage_row[1] or 0)
    cost_today = round(float(usage_row[2] or 0.0), 6)
    calls_today = int(usage_row[3] or 0)
    model_usage_today = {
        "tokensIn": tokens_in,
        "tokensOut": tokens_out,
        "tokens": tokens_in + tokens_out,
        "costUsd": cost_today,
        "cost": cost_today,
        "calls": calls_today,
    }
    budget = ai.budget_status(db)

    settings = get_settings()
    redis_status = "not_configured"
    if settings.redis_url:
        try:
            import redis

            client = redis.Redis.from_url(
                settings.redis_url, socket_connect_timeout=0.2, socket_timeout=0.2
            )
            client.ping()
            redis_status = "ok"
        except Exception:
            redis_status = "unavailable"
    queue_info = {"status": "ok", "counts": jobs_by_state} if redis_status == "ok" else None
    degraded_reasons: List[str] = []
    if redis_status == "not_configured":
        degraded_reasons.append("Redis 未配置，队列仅保留数据库任务账本")
    elif redis_status != "ok":
        degraded_reasons.append("Redis 不可用，队列仅保留数据库任务账本")
    if not (settings.model_enabled and settings.model_provider and settings.model_name):
        degraded_reasons.append("模型未配置，智能分析使用离线规则降级")

    counts = {
        "users": users_total,
        "scopes": scopes_total,
        "sources": sources_total,
        "posts": posts_total,
        "events": events_total,
        "evidence": evidence_total,
        "openTasks": open_tasks,
        "reports": reports_total,
        "publishedReports": published_reports,
        "reviewsPending": reviews_pending,
        "auditLogs": audit_total,
        "auditsRecent": audits_recent,
        "deliveries": deliveries_total,
        "jobs": jobs_total,
        "backups": backup_total,
        "backupsCompleted": backups_completed,
    }
    audits = {
        "total": audit_total,
        "recent": audits_recent,
        "recent24h": audits_recent,
        "recentHours": 24,
    }
    backups = {
        "total": backup_total,
        "completed": backups_completed,
        "latestAt": iso(latest_backup.created_at) if latest_backup is not None else None,
        "latestStatus": latest_backup.status if latest_backup is not None else None,
    }
    last_successful_source_id = latest_source.id if latest_source is not None else None
    return {
        "counts": counts,
        "events": events_total,
        "posts": posts_total,
        "sources": sources,
        "sourcesTotal": sources_total,
        "sourcesActive": sources["active"],
        "sourcesError": sources["error"],
        "deliveries": deliveries,
        "deliveriesByState": deliveries_by_state,
        "deliveriesTotal": deliveries_total,
        "jobs": jobs,
        "jobsByState": jobs_by_state,
        "jobsTotal": jobs_total,
        "audits": audits,
        "auditsRecent": audits_recent,
        "auditsRecent24h": audits_recent,
        "modelUsageToday": model_usage_today,
        "modelTokensToday": tokens_in + tokens_out,
        "modelCostUsdToday": cost_today,
        "budgetStatus": budget,
        "queue": queue_info,
        "redis": {"status": redis_status},
        "degraded": bool(degraded_reasons),
        "degradedReasons": degraded_reasons,
        "backups": backups,
        "backupsCount": backup_total,
        "lastSuccessfulSource": last_successful_source,
        "lastSuccessfulSourceId": last_successful_source_id,
        "lastSourceSuccessAt": last_successful_source["lastOkAt"] if last_successful_source else None,
        "generatedAt": iso(now),
    }


@router.get("/ops/metrics")
def ops_metrics(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    return wrap(_collect_metrics(db), request)


def _prom_escape(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _prom_number(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return f"{float(value):.6f}"


def _render_prometheus(metrics: dict) -> str:
    lines: List[str] = []

    def add(name: str, value: Any, labels: Optional[Dict[str, Any]] = None) -> None:
        suffix = ""
        if labels:
            label_text = ",".join(f'{key}="{_prom_escape(val)}"' for key, val in labels.items())
            suffix = "{" + label_text + "}"
        lines.append(f"{name}{suffix} {_prom_number(value)}")

    lines.extend([
        "# HELP fsr_events_total Total number of events.",
        "# TYPE fsr_events_total gauge",
    ])
    add("fsr_events_total", metrics["counts"]["events"])
    lines.extend([
        "# HELP fsr_posts_total Total number of posts.",
        "# TYPE fsr_posts_total gauge",
    ])
    add("fsr_posts_total", metrics["counts"]["posts"])
    lines.extend([
        "# HELP fsr_sources_total Total number of sources.",
        "# TYPE fsr_sources_total gauge",
        "# HELP fsr_sources_active Number of active sources.",
        "# TYPE fsr_sources_active gauge",
        "# HELP fsr_sources_error Number of sources in error.",
        "# TYPE fsr_sources_error gauge",
    ])
    add("fsr_sources_total", metrics["sources"]["total"])
    add("fsr_sources_active", metrics["sources"]["active"])
    add("fsr_sources_error", metrics["sources"]["error"])
    add("fsr_sources_paused", metrics["sources"]["paused"])
    lines.extend([
        "# HELP fsr_deliveries_total Total number of deliveries.",
        "# TYPE fsr_deliveries_total gauge",
        "# HELP fsr_deliveries Deliveries by state.",
        "# TYPE fsr_deliveries gauge",
    ])
    add("fsr_deliveries_total", metrics["deliveries"]["total"])
    for state in sorted(metrics["deliveriesByState"]):
        add("fsr_deliveries", metrics["deliveriesByState"][state], {"state": state})
    lines.extend([
        "# HELP fsr_jobs_total Total number of jobs.",
        "# TYPE fsr_jobs_total gauge",
        "# HELP fsr_jobs Jobs by status.",
        "# TYPE fsr_jobs gauge",
    ])
    add("fsr_jobs_total", metrics["jobs"]["total"])
    for status in sorted(metrics["jobsByState"]):
        add("fsr_jobs", metrics["jobsByState"][status], {"status": status})
    lines.extend([
        "# HELP fsr_audits_total Total number of audit records.",
        "# TYPE fsr_audits_total gauge",
        "# HELP fsr_audits_recent_24h Audit records in the last 24 hours.",
        "# TYPE fsr_audits_recent_24h gauge",
    ])
    add("fsr_audits_total", metrics["audits"]["total"])
    add("fsr_audits_recent_24h", metrics["audits"]["recent"])
    lines.extend([
        "# HELP fsr_model_tokens_today Total model tokens used today.",
        "# TYPE fsr_model_tokens_today gauge",
        "# HELP fsr_model_cost_usd_today Estimated model cost in USD today.",
        "# TYPE fsr_model_cost_usd_today gauge",
    ])
    add("fsr_model_tokens_today", metrics["modelUsageToday"]["tokens"])
    add("fsr_model_cost_usd_today", metrics["modelUsageToday"]["costUsd"])
    budget = metrics["budgetStatus"]
    lines.extend([
        "# HELP fsr_budget_used_usd Model cost used today against budget.",
        "# TYPE fsr_budget_used_usd gauge",
        "# HELP fsr_budget_usd Configured daily model budget in USD.",
        "# TYPE fsr_budget_usd gauge",
        "# HELP fsr_budget_ratio Today's model cost budget ratio.",
        "# TYPE fsr_budget_ratio gauge",
        "# HELP fsr_budget_paused Whether non-essential analysis is paused by budget.",
        "# TYPE fsr_budget_paused gauge",
    ])
    add("fsr_budget_used_usd", budget.get("usedUsd", 0.0))
    add("fsr_budget_usd", budget.get("budgetUsd", 0.0))
    add("fsr_budget_ratio", budget.get("ratio", 0.0))
    add("fsr_budget_paused", 1 if budget.get("paused") else 0)
    lines.extend([
        "# HELP fsr_backups_total Total number of backup records.",
        "# TYPE fsr_backups_total gauge",
        "# HELP fsr_queue_degraded Whether the Redis queue is unavailable.",
        "# TYPE fsr_queue_degraded gauge",
    ])
    add("fsr_backups_total", metrics["backups"]["total"])
    add("fsr_queue_degraded", 1 if metrics["queue"] is None else 0)
    return "\n".join(lines) + "\n"


@router.get("/ops/metrics/prometheus")
def ops_metrics_prometheus(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    metrics = _collect_metrics(db)
    return Response(
        content=_render_prometheus(metrics),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
