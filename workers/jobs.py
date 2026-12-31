"""FSR 同步任务实现（不依赖 Celery/Redis，可直接在测试与脚本中调用）。

约定：
- 每个公开函数自行打开/关闭数据库会话，返回纯 JSON 可序列化 dict；
- 业务写入复用 ``app.services`` 与 ``app.models``，不复制规则/评分/采集逻辑；
- 失败不伪造成功：外部渠道未批准/未配置时保持失败状态，结果未知不重试；
- 不记录密钥、Webhook 完整地址、正文与提问。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession

from app import db as app_db
from app.audit import audit
from app.config import get_settings
from app.models import (
    AnalysisRun,
    AppSetting,
    AuditLog,
    Backup,
    Channel,
    Citation,
    Claim,
    Delivery,
    DeliveryReceipt,
    Event,
    EventEvidence,
    EventRevision,
    Evidence,
    IdempotencyKey,
    Impact,
    InboxItem,
    MonitorDiff,
    OutboxEvent,
    PollRun,
    Post,
    PostRevision,
    Profile,
    ProfileRevision,
    Reading,
    Report,
    ReportEdition,
    ReportExport,
    ReportSchedule,
    RestoreDrill,
    Rule,
    Scope,
    SearchChunk,
    Session as SessionModel,
    Source,
    Task,
    User,
)
from app.policy import can_read, readable_condition
from app.services import ai, backup as backup_service, channel_adapters, collect, delivery as delivery_service, rules_engine, runtime_policy

logger = logging.getLogger("fsr.workers")

POLL_LEASE = timedelta(minutes=15)
RETRY_DELAYS_MINUTES: Tuple[int, ...] = (1, 5, 30)
HELD_RETENTION_KEY = "retention.hold"
PROTECTED_AUDIT_OBJECT = "retention"

_CREDENTIAL_RE = re.compile(r"(https?://)[^/\s@]+@")
_SPACE_RE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite 读回的时间可能不带时区，统一按 UTC 处理（存储约定为 UTC）。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_now(value: Any = None) -> datetime:
    if value is None:
        return _utcnow()
    if isinstance(value, datetime):
        return _aware(value)  # type: ignore[return-value]
    text = str(value).strip()
    if not text:
        return _utcnow()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return _aware(datetime.fromisoformat(text))  # type: ignore[return-value]


def _safe_error(exc: BaseException) -> str:
    text = _SPACE_RE.sub(" ", str(exc)).strip()
    text = _CREDENTIAL_RE.sub(r"\1[redacted]@", text)
    return (text or exc.__class__.__name__)[:400]


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(0, int(str(raw).strip()))
    except ValueError:
        return default


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _cache_key(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=_json_default)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 采集：poll_source / dispatch_polling
# ---------------------------------------------------------------------------


def _fetch_source_items(source: Source, now: datetime) -> Tuple[List[Dict[str, Any]], int, bool, Optional[str]]:
    """抓取并解析来源；返回 (items, omittedHistory, firstPoll, newSnapshot)。不写库。"""
    provider = source.provider
    cursor = dict(source.cursor or {})
    # 首次接入：既没有主轮询水位、也没有历史回补记录与 liveSince。
    first_poll = not cursor.get("lastRunAt") and not cursor.get("lastBackfillAt") and not cursor.get("liveSince")
    config = dict(source.config or {})
    new_snapshot: Optional[str] = None
    omitted = 0
    if provider == "manual":
        return [], 0, first_poll, None
    if provider == "web_diff":
        previous = str(config.get("lastSnapshot") or "")
        text = collect.fetch_text(source.url, headers=config.get("headers"), profile=config.get("headerProfile") or "rotate", max_bytes=int(config.get("maxBytes") or 2_000_000))
        raw_items = collect.parse_web_diff(previous, text, source.url)
        new_snapshot = text[:500_000]
    elif provider == "rss":
        text = collect.fetch_text(source.url, headers=config.get("headers"), profile=config.get("headerProfile") or "rotate", max_bytes=int(config.get("maxBytes") or 2_000_000))
        raw_items = collect.parse_rss(text, source.url)
    elif provider == "json_api":
        text = collect.fetch_text(source.url, headers=config.get("headers"), profile=config.get("headerProfile") or "rotate", max_bytes=int(config.get("maxBytes") or 2_000_000))
        raw_items = collect.parse_json_api(text)
    else:
        raise collect.CollectError("不支持的来源类型。")
    items = [collect.normalize_item(item, index) for index, item in enumerate(raw_items)]
    if first_poll:
        # 首次接入只取最近 7 天、最多 100 条并标记历史；其余留给显式回补。
        items, omitted = collect.apply_history_window(items, now=now, days=7, limit=100)
    elif cursor.get("liveSince"):
        # 首次接入后只把 liveSince 之后发布的条目作为实时新增，避免历史窗口外条目被当作新内容补入。
        live_since = _parse_now(cursor.get("liveSince"))
        items = [
            item for item in items
            if item.get("publishedAt") is None or _aware(item.get("publishedAt")) >= live_since  # type: ignore[operator]
        ]
    return items, omitted, first_poll, new_snapshot


def poll_source(
    source_id: str,
    *,
    force: bool = False,
    run_key: Optional[str] = None,
    now: Any = None,
) -> Dict[str, Any]:
    """抓取单个来源：租约去重 → 抓取解析 → 事务写入原文/证据/游标 → 健康状态。"""
    moment = _parse_now(now)
    if not source_id:
        return {"status": "invalid", "error": "source_id_required"}

    db = app_db.SessionLocal()
    try:
        source = db.get(Source, source_id)
        if source is None:
            return {"status": "not_found", "sourceId": source_id}
        if source.state == "paused":
            return {"status": "skipped", "reason": "paused", "sourceId": source_id}
        if source.provider == "manual":
            return {"status": "skipped", "reason": "manual_source", "sourceId": source_id}

        interval = max(60, int(source.schedule_seconds or 3600))
        if run_key:
            key = run_key
        elif force:
            key = f"poll:{source.id}:{int(moment.timestamp())}:{uuid.uuid4().hex[:8]}"
        else:
            key = f"poll:{source.id}:{int(moment.timestamp() // interval)}"
        lease_until = moment + POLL_LEASE
        existing = db.scalar(select(PollRun).where(PollRun.run_key == key))
        if existing is not None:
            existing_lease = _aware(existing.lease_until)
            if existing.status == "succeeded":
                return {"status": "skipped", "reason": "already_succeeded", "sourceId": source_id, "runKey": key}
            if existing.status == "running" and existing_lease is not None and existing_lease > moment:
                return {"status": "skipped", "reason": "lease_active", "sourceId": source_id, "runKey": key}
            run = existing
            run.status = "running"
            run.lease_until = lease_until
            run.error = None
            run.finished_at = None
            run.cursor_before = dict(source.cursor or {})
            db.commit()
        else:
            run = PollRun(
                source_id=source.id,
                run_key=key,
                status="running",
                cursor_before=dict(source.cursor or {}),
                cursor_after={},
                counts={},
                suppress_delivery=True,
                lease_until=lease_until,
            )
            db.add(run)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return {"status": "skipped", "reason": "duplicate_dispatch", "sourceId": source_id, "runKey": key}
        source_db_id = source.id
        run_id = run.id
    finally:
        db.close()

    # 网络抓取在数据库事务之外执行，避免长时间持锁。
    fetch_error: Optional[str] = None
    items: List[Dict[str, Any]] = []
    omitted = 0
    first_poll = False
    new_snapshot: Optional[str] = None
    try:
        db = app_db.SessionLocal()
        try:
            source = db.get(Source, source_db_id)
            if source is None:
                return {"status": "not_found", "sourceId": source_db_id}
            items, omitted, first_poll, new_snapshot = _fetch_source_items(source, moment)
        finally:
            db.close()
    except Exception as exc:  # 白名单/网络/解析错误统一记录健康失败
        fetch_error = _safe_error(exc)

    if fetch_error is not None:
        db = app_db.SessionLocal()
        try:
            source = db.get(Source, source_db_id)
            run = db.get(PollRun, run_id)
            if source is None or run is None:
                return {"status": "not_found", "sourceId": source_db_id}
            if run.status != "running" or _aware(run.lease_until) != _aware(lease_until):
                return {"status": "skipped", "reason": "lease_lost", "sourceId": source_db_id, "runKey": key}
            collect.record_source_failure(db, source, fetch_error)
            run.status = "failed"
            run.error = fetch_error
            run.counts = {"fetched": 0, "error": 1}
            run.cursor_after = dict(source.cursor or {})
            run.finished_at = _utcnow()
            run.lease_until = None
            audit(
                db,
                actor_id=None,
                action="source.poll",
                object_type="source",
                object_id=source.id,
                scope_id=source.scope_id,
                result="failed",
                diff={
                    "consecutiveFailures": source.consecutive_failures,
                    "state": source.state,
                    "runKey": key,
                },
            )
            db.commit()
            return {
                "status": "failed",
                "sourceId": source.id,
                "runKey": key,
                "error": fetch_error,
                "consecutiveFailures": source.consecutive_failures,
                "sourceState": source.state,
            }
        finally:
            db.close()

    # 写入阶段：租约校验 + ingest_items 同一事务 + 计数/审计。
    db = app_db.SessionLocal()
    try:
        source = db.get(Source, source_db_id)
        run = db.get(PollRun, run_id)
        if source is None or run is None:
            return {"status": "not_found", "sourceId": source_db_id}
        if run.status != "running" or _aware(run.lease_until) != _aware(lease_until):
            return {"status": "skipped", "reason": "lease_lost", "sourceId": source_db_id, "runKey": key}
        try:
            counts = collect.ingest_items(
                db,
                source=source,
                items=items,
                historical=first_poll,
                suppress_delivery=True,
            )
            cursor = dict(source.cursor or {})
            if first_poll:
                # collect.ingest_items(historical=True) 只写 lastBackfillAt，不推进主轮询水位；
                # liveSince 作为后续实时轮询的起点，避免将未回补的旧条目当新内容写入。
                cursor["liveSince"] = moment.isoformat()
            elif (run.cursor_before or {}).get("liveSince"):
                cursor["liveSince"] = (run.cursor_before or {})["liveSince"]
            cursor.update(
                {
                    "items": len(items),
                    "historical": first_poll,
                    "omittedHistory": omitted,
                    "provider": source.provider,
                }
            )
            source.cursor = cursor
            if new_snapshot is not None:
                source.config = {**dict(source.config or {}), "lastSnapshot": new_snapshot}
            # 抓取与写入成功即视为来源健康；首次历史回补也代表本次实时抓取成功。
            if source.last_ok_at is None or first_poll:
                source.last_ok_at = moment
            source.last_error = None
            source.consecutive_failures = 0
            if source.state == "error":
                source.state = "active"
            run.status = "succeeded"
            run.cursor_after = dict(source.cursor or {})
            run.counts = {
                "fetched": len(items),
                "historical": first_poll,
                "omittedHistory": omitted,
                **counts,
            }
            run.error = None
            run.finished_at = _utcnow()
            run.lease_until = None
            audit(
                db,
                actor_id=None,
                action="source.poll",
                object_type="source",
                object_id=source.id,
                scope_id=source.scope_id,
                result="ok",
                diff={
                    "runKey": key,
                    "fetched": len(items),
                    "historical": first_poll,
                    "createdPosts": counts.get("createdPosts", 0),
                    "updatedRevisions": counts.get("updatedRevisions", 0),
                    "rejectedByQuality": counts.get("rejectedByQuality", 0),
                },
            )
            db.commit()
            return {
                "status": "succeeded",
                "sourceId": source.id,
                "runKey": key,
                "fetched": len(items),
                "historical": first_poll,
                "omittedHistory": omitted,
                "counts": counts,
            }
        except Exception as exc:
            db.rollback()
            error = _safe_error(exc)
            source = db.get(Source, source_db_id)
            run = db.get(PollRun, run_id)
            if source is None or run is None:
                return {"status": "failed", "sourceId": source_db_id, "error": error}
            collect.record_source_failure(db, source, error)
            run.status = "failed"
            run.error = error
            run.counts = {"fetched": len(items), "error": 1}
            run.cursor_after = dict(source.cursor or {})
            run.finished_at = _utcnow()
            run.lease_until = None
            audit(
                db,
                actor_id=None,
                action="source.poll",
                object_type="source",
                object_id=source.id,
                scope_id=source.scope_id,
                result="failed",
                diff={
                    "consecutiveFailures": source.consecutive_failures,
                    "state": source.state,
                    "runKey": key,
                },
            )
            db.commit()
            return {
                "status": "failed",
                "sourceId": source.id,
                "runKey": key,
                "error": error,
                "consecutiveFailures": source.consecutive_failures,
                "sourceState": source.state,
            }
    finally:
        db.close()


def dispatch_polling(*, now: Any = None, limit: int = 200) -> Dict[str, Any]:
    """挑选到期的启用来源入队（不直接抓取）。错误来源按连续失败次数指数退避。"""
    moment = _parse_now(now)
    limit = max(1, min(int(limit or 200), 1000))
    db = app_db.SessionLocal()
    try:
        sources = db.scalars(
            select(Source)
            .where(Source.state.in_(("active", "error")), Source.provider != "manual")
            .order_by(Source.last_run_at.asc().nullsfirst())
            .limit(limit * 4)
        ).all()
        due: List[str] = []
        for source in sources:
            last = _aware(source.last_run_at)
            failures = int(source.consecutive_failures or 0)
            interval = max(60, int(source.schedule_seconds or 3600))
            if failures:
                interval = min(interval * (2 ** min(failures, 4)), 86_400)
            if last is None or last + timedelta(seconds=interval) <= moment:
                due.append(source.id)
            if len(due) >= limit:
                break
    finally:
        db.close()

    # 延迟导入，避免 Celery 模块在纯同步测试中产生额外依赖/循环。
    from .celery_app import celery_app

    enqueued = 0
    failed = 0
    for source_id in due:
        try:
            celery_app.send_task("workers.tasks.poll_source", args=[source_id], queue="polling")
            enqueued += 1
        except Exception as exc:
            failed += 1
            logger.warning("dispatch_polling enqueue failed: %s", _safe_error(exc))
    return {"status": "ok", "due": len(due), "enqueued": enqueued, "failed": failed}


# ---------------------------------------------------------------------------
# 分析：analyze_event
# ---------------------------------------------------------------------------


def analyze_event(event_id: str, *, force: bool = False) -> Dict[str, Any]:
    """离线抽取事件事实并写入待核修订；不覆盖人工修订/结论，不改变事件验证状态。"""
    if not event_id:
        return {"status": "invalid", "error": "event_id_required"}
    settings = get_settings()
    db = app_db.SessionLocal()
    try:
        event = db.get(Event, event_id)
        if event is None:
            return {"status": "not_found", "eventId": event_id}
        if event.merged_into_id:
            return {"status": "skipped", "reason": "merged", "eventId": event_id}
        if event.status in ("withdrawn", "deleted", "archived"):
            return {"status": "skipped", "reason": "event_inactive", "eventId": event_id}

        existing_rev = db.scalar(
            select(EventRevision).where(
                EventRevision.event_id == event.id, EventRevision.rev == event.current_rev
            )
        )
        human_locked = existing_rev is not None and (
            existing_rev.created_by is not None
            or existing_rev.verification in ("verified", "disputed", "withdrawn")
            or existing_rev.status in ("verified", "disputed", "withdrawn")
        )
        if human_locked and not force:
            return {"status": "skipped", "reason": "human_revision_protected", "eventId": event.id}

        evidence_rows = db.scalars(
            select(Evidence)
            .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
            .where(EventEvidence.event_id == event.id)
        ).all()
        evidence_map = {ev.id: ev for ev in evidence_rows}
        input_refs: List[Dict[str, Any]] = [{"eventId": event.id, "rev": event.current_rev}]
        for ev in sorted(evidence_rows, key=lambda row: row.id):
            input_refs.append({"evidenceId": ev.id, "digest": ev.digest or "", "status": ev.status})
        cache_key = _cache_key(
            "extract-v1",
            event.id,
            event.current_rev,
            "offline-rules",
            [(ev.id, ev.digest or "", ev.status) for ev in sorted(evidence_rows, key=lambda row: row.id)],
        )

        if not force:
            prior = db.scalar(
                select(AnalysisRun).where(
                    AnalysisRun.cache_key == cache_key,
                    AnalysisRun.task == "extract",
                    AnalysisRun.status == "succeeded",
                )
            )
            if prior is not None:
                return {"status": "cached", "eventId": event.id, "analysisRunId": prior.id}

        budget = ai.budget_status(db)
        if budget.get("paused") and not force:
            run = AnalysisRun(
                task="extract",
                scope_id=event.scope_id,
                classification=event.classification,
                input_refs=input_refs,
                model="offline-rules",
                prompt_rev="extract-v1",
                status="skipped",
                validation={"reason": "budget_exhausted", "budget": budget},
                output={},
                cache_key=None,
                created_by=None,
            )
            db.add(run)
            db.flush()
            audit(
                db,
                actor_id=None,
                action="event.analyze",
                object_type="event",
                object_id=event.id,
                scope_id=event.scope_id,
                result="skipped",
                diff={"reason": "budget_exhausted", "analysisRunId": run.id},
            )
            db.commit()
            return {"status": "paused", "reason": "budget_exhausted", "eventId": event.id, "analysisRunId": run.id}

        started = _utcnow()
        try:
            payload = ai.offline_analyze_event(event, list(evidence_map.values()))
            ai.validate_analysis(payload, evidence_map)
        except Exception as exc:
            error = _safe_error(exc)
            run = AnalysisRun(
                task="extract",
                scope_id=event.scope_id,
                classification=event.classification,
                input_refs=input_refs,
                model="offline-rules",
                prompt_rev="extract-v1",
                status="failed",
                validation={"schema": False, "error": error},
                output={},
                cache_key=None,
                latency_ms=int((_utcnow() - started).total_seconds() * 1000),
                error=error,
                created_by=None,
            )
            db.add(run)
            db.flush()
            audit(
                db,
                actor_id=None,
                action="event.analyze",
                object_type="event",
                object_id=event.id,
                scope_id=event.scope_id,
                result="failed",
                diff={"reason": "validation_failed", "analysisRunId": run.id},
            )
            db.commit()
            return {"status": "failed", "eventId": event.id, "analysisRunId": run.id, "error": error}

        revision_written = False
        claims_written = 0
        impacts_written = 0
        if existing_rev is None:
            new_rev = EventRevision(
                event_id=event.id,
                rev=event.current_rev,
                headline=payload["headline"],
                summary=event.summary or "",
                facts=payload["facts"],
                unresolved=payload["unresolved"],
                status="pending",
                score=event.score,
                score_components=dict(event.score_components or {}),
                verification="pending",
                change_reason="offline_analysis",
                created_by=None,
            )
            db.add(new_rev)
            db.flush()
            revision_written = True
            for fact in payload["facts"]:
                db.add(
                    Claim(
                        event_revision_id=new_rev.id,
                        statement=fact["statement"],
                        kind="fact",
                        evidence_ids=list(fact["evidenceIds"]),
                        verification="pending",
                    )
                )
                claims_written += 1
            # 回填证据关联到本次修订，保持证据可追溯（不改变证据自身内容）。
            links = db.scalars(
                select(EventEvidence).where(
                    EventEvidence.event_id == event.id,
                    EventEvidence.event_revision_id.is_(None),
                )
            ).all()
            for link in links:
                link.event_revision_id = new_rev.id

            for impact in payload.get("impacts") or []:
                profile_rev = db.get(ProfileRevision, str(impact.get("profileRevision")))
                if profile_rev is None:
                    continue
                profile = db.get(Profile, profile_rev.profile_id)
                # 影响只落在画像所属的同一范围，且画像必须已生效。
                if (
                    profile is None
                    or profile.status != "active"
                    or profile.scope_id != event.scope_id
                    or profile.current_revision_id != profile_rev.id
                ):
                    continue
                duplicate = db.scalar(
                    select(Impact).where(
                        Impact.event_revision_id == new_rev.id,
                        Impact.profile_revision_id == profile_rev.id,
                        Impact.analysis_version == "v1",
                    )
                )
                if duplicate is not None:
                    continue
                db.add(
                    Impact(
                        event_revision_id=new_rev.id,
                        profile_revision_id=profile_rev.id,
                        scope_id=event.scope_id,
                        classification=event.classification,
                        hypothesis=impact["hypothesis"],
                        condition=impact["condition"],
                        check=impact["check"],
                        evidence_ids=list(impact["evidenceIds"]),
                        status="active",
                        generated_by="rules",
                        model="offline-rules",
                        analysis_version="v1",
                    )
                )
                impacts_written += 1

        run = AnalysisRun(
            task="extract",
            scope_id=event.scope_id,
            classification=event.classification,
            input_refs=input_refs,
            model="offline-rules",
            prompt_rev="extract-v1",
            status="succeeded",
            validation={
                "schema": True,
                "policy": "evidence_in_active_scope",
                "humanReviewRequired": True,
                "modelEnabled": bool(settings.model_enabled),
                "externalModelUsed": False,
            },
            output=payload,
            cache_key=cache_key,
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=int((_utcnow() - started).total_seconds() * 1000),
            error=None,
            created_by=None,
        )
        db.add(run)
        db.flush()
        audit(
            db,
            actor_id=None,
            action="event.analyze",
            object_type="event",
            object_id=event.id,
            scope_id=event.scope_id,
            result="ok",
            diff={
                "rev": event.current_rev,
                "revisionWritten": revision_written,
                "claims": claims_written,
                "impacts": impacts_written,
                "analysisRunId": run.id,
                "externalModelUsed": False,
            },
        )
        db.commit()
        return {
            "status": "succeeded",
            "eventId": event.id,
            "analysisRunId": run.id,
            "rev": event.current_rev,
            "revisionWritten": revision_written,
            "claims": claims_written,
            "impacts": impacts_written,
            "externalModelUsed": False,
        }
    except IntegrityError:
        db.rollback()
        return {"status": "skipped", "reason": "concurrent_revision", "eventId": event_id}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 规则评估：evaluate_rules
# ---------------------------------------------------------------------------


def _scope_tree_ids(db: DBSession, root_scope_id: str) -> List[str]:
    """root 及其全部后代范围（防环）。"""
    seen: List[str] = []
    queue = [root_scope_id]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.append(current)
        children = db.scalars(select(Scope.id).where(Scope.parent_id == current)).all()
        queue.extend(child for child in children if child not in seen)
    return seen


def _scope_chain_ids(db: DBSession, scope_id: str) -> List[str]:
    chain: List[str] = []
    current: Optional[str] = scope_id
    while current and current not in chain:
        chain.append(current)
        scope = db.get(Scope, current)
        current = scope.parent_id if scope is not None else None
    return chain


def evaluate_rules(*, now: Any = None) -> Dict[str, Any]:
    """按启用规则评估当前可读事件；决策与入账复用 ``app.services.delivery``。

    与 API 的规则预演/立即评估共享同一实现：
    - 即时站内命中由服务生成 ``delivered`` Delivery、回执与 InboxItem；
    - 静默与每日限额超额合并为 ``scheduled`` 的 digest，到点由同一服务再次鉴权后生成汇总；
    - 多规则命中同一事件修订/收件人按唯一键合并 ``ruleIds``/``reasons``；
    - 已启用、已审批且总开关开启的外部渠道会生成待发送 Delivery 交由
      ``deliver_pending`` 通过真实适配器发送；不满足条件的记入 ``externalSkipped``。
      评估器自身不发起网络请求，也不伪造成功。

    Worker 以规则所有者作为文档可见性主体（所有者为空/停用时跳过该规则），
    具体收件人由服务逐个 ``can_read`` 鉴权；事件限定在规则范围及其上下级范围、
    回看窗口内，最多 500 条/规则。
    """
    moment = _parse_now(now)
    lookback_days = _env_int("FSR_RULE_LOOKBACK_DAYS", 30)
    cutoff = moment - timedelta(days=lookback_days)
    counts: Dict[str, int] = {"rules": 0, "skippedRules": 0, "invalidRules": 0, "errors": 0}
    totals: Dict[str, int] = {
        "matched": 0,
        "immediate": 0,
        "delivered": 0,
        "inboxCreated": 0,
        "scheduled": 0,
        "digest": 0,
        "deferred": 0,
        "suppressed": 0,
        "deduplicated": 0,
        "externalSkipped": 0,
        "externalScheduled": 0,
        "deliveredDigests": 0,
        "cancelledDigests": 0,
    }
    db = app_db.SessionLocal()
    try:
        rules = db.scalars(
            select(Rule).where(Rule.enabled == True, Rule.status != "archived").order_by(Rule.created_at.asc())  # noqa: E712
        ).all()
        for rule in rules:
            counts["rules"] += 1
            owner: Optional[User] = db.get(User, rule.owner_id) if rule.owner_id else None
            if owner is None or owner.status != "active":
                counts["skippedRules"] += 1
                continue
            try:
                rules_engine.validate_predicate(rule.predicate or {})
            except Exception:
                counts["invalidRules"] += 1
                continue
            try:
                # 规则范围成员可能看到上级（如 company internal）与下级范围的事件。
                scope_ids = list(
                    dict.fromkeys(_scope_chain_ids(db, rule.scope_id) + _scope_tree_ids(db, rule.scope_id))
                )
                events = db.scalars(
                    select(Event)
                    .where(
                        readable_condition(Event, db, owner),
                        Event.scope_id.in_(scope_ids),
                        Event.status == "active",
                        Event.merged_into_id.is_(None),
                        Event.verification != "withdrawn",
                        or_(
                            Event.first_published_at.is_(None),
                            Event.first_published_at >= cutoff,
                            Event.updated_at >= cutoff,
                        ),
                    )
                    .order_by(Event.updated_at.desc())
                    .limit(500)
                ).all()
                documents = delivery_service.build_event_documents(db, owner, events, now=moment)
                summary = delivery_service.evaluate_rule_for_events(
                    db, rule, documents, now=moment, actor_id=None, commit=False
                )
                audit(
                    db,
                    actor_id=None,
                    action="rule.evaluate",
                    object_type="rule",
                    object_id=rule.id,
                    scope_id=rule.scope_id,
                    result="ok",
                    diff={
                        key: summary.get(key)
                        for key in (
                            "matched",
                            "immediate",
                            "deferred",
                            "digest",
                            "suppressed",
                            "deduplicated",
                            "delivered",
                            "scheduled",
                            "inboxCreated",
                            "externalSkipped",
                            "externalScheduled",
                            "deliveredDigests",
                            "cancelledDigests",
                        )
                    },
                )
                db.commit()
                for key in totals:
                    totals[key] += int(summary.get(key) or 0)
            except Exception as exc:
                db.rollback()
                counts["errors"] += 1
                logger.warning("evaluate_rules failed for rule %s: %s", rule.id, _safe_error(exc))
        return {"status": "ok", **counts, **totals}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 投递：deliver_pending
# ---------------------------------------------------------------------------


def _finish_blocked(
    db: DBSession,
    delivery: Delivery,
    moment: datetime,
    state: str,
    code: str,
    *,
    count_attempt: bool = True,
) -> str:
    if count_attempt:
        delivery.attempt_count = int(delivery.attempt_count or 0) + 1
    delivery.state = state
    delivery.last_error = code
    delivery.next_attempt_at = None
    delivery.updated_at = moment
    db.add(
        DeliveryReceipt(
            delivery_id=delivery.id,
            state=state,
            receipt={
                "reason": code,
                "attempt": int(delivery.attempt_count or 0),
                "sent": False,
                "recordedAt": moment.isoformat(),
            },
            created_at=moment,
            updated_at=moment,
        )
    )
    db.commit()
    return state


def _external_delivery_message(delivery: Delivery, event: Optional[Event], channel: Channel) -> Dict[str, Any]:
    """Build the outbound message for an external channel.

    Feishu/WeCom/DingTalk group bots cannot verify their members, so by default
    they only receive a generic notice without the internal title or body
    (service-boundaries §3.4). An approved channel may opt in explicitly with
    ``config.includeContent=true``. Email, Bark and generic webhooks receive the
    authorized delivery title/summary.
    """
    payload = dict(delivery.payload or {})
    kind = str(getattr(channel, "kind", "") or "").strip().lower()
    config = channel.config if isinstance(channel.config, dict) else {}
    include_content = str(config.get("includeContent", "")).strip().lower() in ("1", "true", "yes", "on")
    if kind in channel_adapters.GROUP_CHAT_KINDS and not include_content:
        title = "Frontier Signal Radar通知"
        text = "您有一条新的情报更新，请登录Frontier Signal Radar查看。"
        author = ""
        url = ""
        source = "Frontier Signal Radar"
    else:
        title = str(payload.get("title") or payload.get("headline") or "").strip()
        if not title:
            title = (event.headline or event.title) if event is not None else "情报更新"
        title = title[:500]
        text = str(
            payload.get("summary") or payload.get("text") or payload.get("body")
            or ((event.summary or event.headline) if event is not None else "") or ""
        )
        author = str(payload.get("author") or "")
        url = str(payload.get("url") or payload.get("eventUrl") or "")
        source = str(payload.get("source") or "Frontier Signal Radar")
    posted_at = payload.get("postedAt") or payload.get("posted_at")
    if not posted_at and event is not None:
        published = event.first_published_at or event.occurred_at
        if published is not None:
            posted_at = published.isoformat()
    return {
        "title": title,
        "text": text[:4000],
        "author": author[:120],
        "url": url[:1000],
        "postedAt": str(posted_at or ""),
        "source": source[:120] or "Frontier Signal Radar",
        "kind": delivery.kind,
        "eventId": delivery.event_id,
        "eventRevision": delivery.event_rev,
        "deliveryId": delivery.id,
        "ruleId": delivery.rule_id,
    }


_EXTERNAL_RECEIPT_KEYS = (
    "channel", "providerCode", "httpStatus", "delivered", "acknowledged", "uncertain",
    "businessError", "configError", "legacyPlaceholder", "messageId", "recipientCount",
)


def _external_receipt(
    result: Any,
    kind: str,
    state: str,
    attempts: int,
    moment: datetime,
    *,
    retry_in_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    source = result.receipt if isinstance(getattr(result, "receipt", None), dict) else {}
    receipt: Dict[str, Any] = {
        key: value for key, value in source.items()
        if key in _EXTERNAL_RECEIPT_KEYS and isinstance(value, (str, int, float, bool, type(None)))
    }
    receipt.setdefault("channel", kind)
    receipt.update({
        "providerCode": getattr(result, "provider_code", None) or "channel_error",
        "httpStatus": getattr(result, "http_status", None),
        "reason": getattr(result, "provider_code", None) or "channel_error",
        "state": state,
        "attempt": attempts,
        "retryable": bool(getattr(result, "retryable", False)),
        "recordedAt": moment.isoformat(),
    })
    if retry_in_minutes is not None:
        receipt["retryInMinutes"] = retry_in_minutes
    return receipt


def _deliver_external(
    db: DBSession,
    delivery: Delivery,
    channel: Channel,
    event: Optional[Event],
    moment: datetime,
) -> str:
    """Send one external Delivery through the real adapter and persist its state."""
    message = _external_delivery_message(delivery, event, channel)
    try:
        result = channel_adapters.send_external_channel(channel, message, db=db)
    except Exception as exc:
        # The adapter normally converts every failure into a result; keep the
        # batch alive and be conservative if an unexpected exception escapes.
        logger.warning("external delivery %s adapter raised %s", delivery.id, type(exc).__name__)
        result = channel_adapters.ChannelResult(
            status="unknown",
            provider_code="adapter_error",
            provider_message="渠道发送异常，投递结果未知。",
            retryable=False,
            http_status=None,
            receipt={
                "channel": str(channel.kind or ""),
                "providerCode": "adapter_error",
                "uncertain": True,
                "acknowledged": False,
            },
        )

    attempts = int(delivery.attempt_count or 0) + 1
    delivery.attempt_count = attempts
    delivery.updated_at = moment
    kind = str(channel.kind or "")
    code = str(getattr(result, "provider_code", None) or "channel_error")
    retry_minutes: Optional[int] = None
    receipt_source = result.receipt if isinstance(getattr(result, "receipt", None), dict) else {}

    if result.status == "delivered":
        delivery.state = "delivered"
        delivery.delivered_at = moment
        delivery.last_error = None
        delivery.next_attempt_at = None
        receipt = _external_receipt(result, kind, "delivered", attempts, moment)
        receipt["deliveredAt"] = moment.isoformat()
        db.add(DeliveryReceipt(
            delivery_id=delivery.id, state="delivered", receipt=receipt,
            created_at=moment, updated_at=moment,
        ))
        db.commit()
        return "delivered"

    if receipt_source.get("configError"):
        state = "failed"
        legacy = bool(receipt_source.get("legacyPlaceholder"))
        delivery.last_error = "external_adapter_not_configured" if legacy else "channel_config_error"
        delivery.next_attempt_at = None
    elif code in ("external_delivery_disabled", "channel_disabled", "channel_not_approved"):
        state = "failed"
        delivery.last_error = "external_delivery_not_enabled" if code == "external_delivery_disabled" else code
        delivery.next_attempt_at = None
    elif result.status == "unknown":
        state = "unknown"
        delivery.last_error = code
        delivery.next_attempt_at = None
    elif result.status in ("retry_wait", "failed") and bool(getattr(result, "retryable", False)):
        if attempts <= len(RETRY_DELAYS_MINUTES):
            retry_minutes = RETRY_DELAYS_MINUTES[attempts - 1]
            state = "retry_wait"
            delivery.last_error = code
            delivery.next_attempt_at = moment + timedelta(minutes=retry_minutes)
        else:
            state = "dead"
            delivery.last_error = code
            delivery.next_attempt_at = None
    else:
        state = "dead"
        delivery.last_error = code
        delivery.next_attempt_at = None
    delivery.state = state
    receipt = _external_receipt(result, kind, state, attempts, moment, retry_in_minutes=retry_minutes)
    db.add(DeliveryReceipt(
        delivery_id=delivery.id, state=state, receipt=receipt,
        created_at=moment, updated_at=moment,
    ))
    db.commit()
    return state


def _deliver_one(db: DBSession, delivery: Delivery, moment: datetime) -> str:
    if delivery.state == "unknown":
        return "skipped_unknown"
    if delivery.kind == "digest":
        # digest 由 delivery_service 在规则评估时到点汇总（再次鉴权后生成单条摘要）；此处不拆条投递。
        return "skipped_digest"
    if delivery.state not in ("pending", "retry_wait", "scheduled"):
        return "skipped_state"

    channel: Optional[Channel] = db.get(Channel, delivery.channel_id) if delivery.channel_id else None
    if delivery.channel_id and channel is None:
        return _finish_blocked(db, delivery, moment, "failed", "channel_not_found", count_attempt=False)
    is_in_app = channel is None or channel.kind == "in_app"
    if not is_in_app:
        # 外部渠道：未启用/未审批/外部投递总开关关闭时不进入发送路径，
        # 保持既有 failed 状态与错误码；真实发送由 _deliver_external 完成。
        if not runtime_policy.external_delivery_status(db)["enabled"]:
            code = "external_delivery_not_enabled"
        elif not channel.enabled:
            code = "channel_disabled"
        elif not channel.approved:
            code = "channel_not_approved"
        else:
            code = None
        if code:
            return _finish_blocked(db, delivery, moment, "failed", code)

    recipient_id = delivery.recipient_user_id
    if not recipient_id:
        return _finish_blocked(db, delivery, moment, "cancelled", "missing_recipient", count_attempt=False)
    user = db.get(User, recipient_id)
    if user is None or user.status != "active":
        return _finish_blocked(db, delivery, moment, "cancelled", "recipient_not_active", count_attempt=False)

    event: Optional[Event] = db.get(Event, delivery.event_id) if delivery.event_id else None
    if delivery.event_id and event is None:
        return _finish_blocked(db, delivery, moment, "cancelled", "event_not_found", count_attempt=False)
    if event is not None:
        if event.status in ("withdrawn", "deleted"):
            return _finish_blocked(db, delivery, moment, "cancelled", "content_withdrawn", count_attempt=False)
        if event.merged_into_id and delivery.kind == "alert":
            return _finish_blocked(db, delivery, moment, "cancelled", "event_merged", count_attempt=False)
        # 发前再鉴权：撤权/密级/停用变化在此拦截。
        if not can_read(
            db,
            user,
            scope_id=event.scope_id,
            classification=event.classification,
            owner_id=event.owner_id,
            object_type="event",
            object_id=event.id,
        ):
            return _finish_blocked(db, delivery, moment, "cancelled", "recipient_no_longer_authorized", count_attempt=False)

    if not is_in_app:
        return _deliver_external(db, delivery, channel, event, moment)

    payload = dict(delivery.payload or {})
    title = str(payload.get("title") or "").strip()
    if not title:
        title = (event.headline or event.title) if event is not None else "情报更新"
    title = title[:500]
    dedupe_key = f"delivery:{delivery.id}"
    inbox_item = db.scalar(select(InboxItem).where(InboxItem.dedupe_key == dedupe_key))
    if inbox_item is None:
        inbox_item = InboxItem(
            user_id=user.id,
            kind="update",
            event_id=delivery.event_id,
            event_revision_id=delivery.event_revision_id,
            delivery_id=delivery.id,
            rule_id=delivery.rule_id,
            title=title,
            body="",
            reason=dict(delivery.reason or {}),
            dedupe_key=dedupe_key,
            created_at=moment,
            updated_at=moment,
        )
        db.add(inbox_item)

    delivery.attempt_count = int(delivery.attempt_count or 0) + 1
    delivery.state = "delivered"
    delivery.delivered_at = moment
    delivery.last_error = None
    delivery.next_attempt_at = None
    delivery.updated_at = moment
    db.add(
        DeliveryReceipt(
            delivery_id=delivery.id,
            state="delivered",
            receipt={
                "channel": "in_app",
                "deliveredAt": moment.isoformat(),
                "attempt": delivery.attempt_count,
                "inboxDedupeKey": dedupe_key,
            },
            created_at=moment,
            updated_at=moment,
        )
    )
    db.commit()
    return "delivered"


def _record_delivery_failure(delivery_id: str, exc: BaseException, moment: datetime) -> str:
    """调用方只会在事务回滚后的新会话中调用；仅用于站内/数据库安全失败重试。"""
    db = app_db.SessionLocal()
    try:
        delivery = db.get(Delivery, delivery_id)
        if delivery is None or delivery.state in ("delivered", "unknown", "cancelled", "dead", "failed"):
            return "ignored"
        error = _safe_error(exc)
        attempts = int(delivery.attempt_count or 0) + 1
        delivery.attempt_count = attempts
        delivery.last_error = error
        delivery.updated_at = moment
        if attempts <= len(RETRY_DELAYS_MINUTES):
            delay = RETRY_DELAYS_MINUTES[attempts - 1]
            delivery.state = "retry_wait"
            delivery.next_attempt_at = moment + timedelta(minutes=delay)
            receipt_state = "retry_wait"
        else:
            delay = None
            delivery.state = "dead"
            delivery.next_attempt_at = None
            receipt_state = "dead"
        db.add(
            DeliveryReceipt(
                delivery_id=delivery.id,
                state=receipt_state,
                receipt={
                    "attempt": attempts,
                    "reason": "delivery_error",
                    "retryInMinutes": delay,
                    "recordedAt": moment.isoformat(),
                },
                created_at=moment,
                updated_at=moment,
            )
        )
        db.commit()
        return receipt_state
    except Exception:
        db.rollback()
        logger.exception("record delivery failure failed for %s", delivery_id)
        return "ignored"
    finally:
        db.close()


def deliver_pending(limit: int = 50, *, now: Any = None) -> Dict[str, Any]:
    """处理到期的 pending/scheduled/retry_wait 投递。unknown 永不自动重试。"""
    moment = _parse_now(now)
    limit = max(1, min(int(limit or 50), 500))
    counts = {
        "attempted": 0,
        "delivered": 0,
        "failed": 0,
        "cancelled": 0,
        "retryWait": 0,
        "dead": 0,
        "unknown": 0,
        "skipped": 0,
    }
    db = app_db.SessionLocal()
    try:
        due_condition = and_(
            Delivery.kind != "digest",
            or_(
                and_(
                    Delivery.state.in_(("pending", "retry_wait")),
                    or_(Delivery.next_attempt_at.is_(None), Delivery.next_attempt_at <= moment),
                ),
                and_(
                    Delivery.state == "scheduled",
                    or_(Delivery.scheduled_for.is_(None), Delivery.scheduled_for <= moment),
                ),
            ),
        )
        ids = list(
            db.scalars(
                select(Delivery.id)
                .where(due_condition)
                .order_by(Delivery.created_at.asc(), Delivery.id.asc())
                .limit(limit)
            ).all()
        )
    finally:
        db.close()

    for delivery_id in ids:
        counts["attempted"] += 1
        db = app_db.SessionLocal()
        try:
            delivery = db.get(Delivery, delivery_id)
            if delivery is None:
                counts["skipped"] += 1
                continue
            if delivery.state == "unknown":
                counts["skipped"] += 1
                continue
            outcome = _deliver_one(db, delivery, moment)
            if outcome == "delivered":
                counts["delivered"] += 1
            elif outcome == "retry_wait":
                counts["retryWait"] += 1
            elif outcome == "unknown":
                counts["unknown"] += 1
            elif outcome == "dead":
                counts["dead"] += 1
            elif outcome in ("failed", "cancelled"):
                counts[outcome] += 1
            else:
                counts["skipped"] += 1
        except Exception as exc:
            db.rollback()
            outcome = _record_delivery_failure(delivery_id, exc, moment)
            if outcome == "retry_wait":
                counts["retryWait"] += 1
            elif outcome == "dead":
                counts["dead"] += 1
            else:
                counts["skipped"] += 1
        finally:
            db.close()
    return {"status": "ok", **counts}


# ---------------------------------------------------------------------------
# 报告：generate_reports
# ---------------------------------------------------------------------------


def _window_key(cadence: str, moment: datetime, tz: str) -> str:
    local = moment.astimezone(ZoneInfo(tz))
    if cadence == "daily":
        return local.strftime("%Y-%m-%d")
    if cadence == "weekly":
        iso = local.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    if cadence == "monthly":
        return local.strftime("%Y-%m")
    return local.strftime("%Y-%m-%d")


def _add_months(value: datetime, months: int = 1) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return value.replace(year=year, month=month, day=day)


def _advance_due(due: datetime, cadence: str, moment: datetime) -> datetime:
    step = timedelta(days=1 if cadence == "daily" else 7)
    candidate = due
    guard = 0
    while candidate <= moment and guard < 400:
        candidate = _add_months(candidate, 1) if cadence == "monthly" else candidate + step
        guard += 1
    if candidate <= moment:
        candidate = moment + step
    return candidate


def generate_reports(*, now: Any = None) -> Dict[str, Any]:
    """为到期 ReportSchedule 生成同周期唯一草稿；不审批、不外发、不建投递。"""
    moment = _parse_now(now)
    counts = {"schedules": 0, "created": 0, "skippedDuplicate": 0, "skippedInvalid": 0, "failed": 0}
    db = app_db.SessionLocal()
    try:
        schedules = db.scalars(
            select(ReportSchedule).where(
                ReportSchedule.enabled == True,  # noqa: E712
                or_(ReportSchedule.next_run_at.is_(None), ReportSchedule.next_run_at <= moment),
            )
        ).all()
        for schedule in schedules:
            counts["schedules"] += 1
            tz = schedule.timezone or "Asia/Shanghai"
            try:
                ZoneInfo(tz)
            except Exception:
                tz = "Asia/Shanghai"
            cadence = schedule.cadence if schedule.cadence in ("daily", "weekly", "monthly") else "weekly"
            key = _window_key(cadence, moment, tz)
            marker_key = f"schedule_window:{schedule.id}:{key}"
            if schedule.window_key == key and schedule.last_run_at is not None:
                counts["skippedDuplicate"] += 1
                schedule.next_run_at = _advance_due(_aware(schedule.next_run_at) or moment, cadence, moment)
                db.commit()
                continue
            base = db.get(Report, schedule.report_id)
            if base is None or base.owner_id is None or base.scope_id != schedule.scope_id:
                counts["skippedInvalid"] += 1
                continue
            marker = db.scalar(select(AppSetting).where(AppSetting.key == marker_key))
            if marker is not None:
                counts["skippedDuplicate"] += 1
                schedule.window_key = key
                schedule.last_run_at = moment
                schedule.next_run_at = _advance_due(_aware(schedule.next_run_at) or moment, cadence, moment)
                db.commit()
                continue
            try:
                db.add(AppSetting(key=marker_key, value={"scheduleId": schedule.id, "windowKey": key}, created_at=moment, updated_at=moment))
                report = Report(
                    title=f"{base.title} · {key}"[:500],
                    kind=cadence,
                    scope_id=base.scope_id,
                    classification=base.classification,
                    owner_id=base.owner_id,
                    template_id=base.template_id,
                    status="draft",
                    cutoff=moment,
                    created_at=moment,
                    updated_at=moment,
                )
                db.add(report)
                db.flush()
                edition = ReportEdition(
                    report_id=report.id,
                    rev=1,
                    title=report.title,
                    sections=[],
                    input_refs=[],
                    status="draft",
                    author_id=base.owner_id,
                    approver_id=None,
                    audience_scope_id=base.scope_id,
                    audience_classification=base.classification,
                    published_at=None,
                    version=1,
                    created_at=moment,
                    updated_at=moment,
                )
                db.add(edition)
                db.flush()
                report.current_edition_id = edition.id
                schedule.window_key = key
                schedule.last_run_at = moment
                schedule.next_run_at = _advance_due(_aware(schedule.next_run_at) or moment, cadence, moment)
                audit(
                    db,
                    actor_id=None,
                    action="report.scheduled_draft",
                    object_type="report",
                    object_id=report.id,
                    scope_id=report.scope_id,
                    result="ok",
                    diff={"scheduleId": schedule.id, "windowKey": key, "reportId": report.id, "published": False},
                )
                db.commit()
                counts["created"] += 1
            except IntegrityError:
                db.rollback()
                counts["skippedDuplicate"] += 1
            except Exception as exc:
                db.rollback()
                counts["failed"] += 1
                logger.warning("generate_reports failed for schedule %s: %s", schedule.id, _safe_error(exc))
    finally:
        db.close()
    return {"status": "ok", **counts}


# ---------------------------------------------------------------------------
# 运维：maintenance / run_restore_drill
# ---------------------------------------------------------------------------


def maintenance(*, now: Any = None) -> Dict[str, Any]:
    """按保留期清理运行性数据并写审计。

    清理：过期会话、过期幂等键、到期浏览记录、已读且到期的站内通知、已完成 outbox，
    以及管理员 retention 策略约束下的过期审计日志、导出记录和**无证据链/报告/任务/
    引用依赖**的过期原文。事件、报告、答案、分析运行与备份仍不自动删除；监管保留由
    AppSetting ``retention.hold``（{"enabled": true}）整体暂停。
    """
    moment = _parse_now(now)
    db = app_db.SessionLocal()
    policies = {
        "sessionGraceDays": _env_int("FSR_RETENTION_SESSION_DAYS", 7),
        "idempotencyGraceDays": _env_int("FSR_RETENTION_IDEMPOTENCY_DAYS", 1),
        "readingsDays": _env_int("FSR_RETENTION_READINGS_DAYS", 30),
        "inboxReadDays": _env_int("FSR_RETENTION_INBOX_DAYS", 90),
        "outboxDays": _env_int("FSR_RETENTION_OUTBOX_DAYS", 30),
    }
    try:
        policies.update(runtime_policy.retention_days(db))
    except Exception:
        logger.exception("Failed to read runtime retention policy; falling back to environment defaults")
        generic = _env_int("FSR_RETENTION_DAYS", 0)
        policies.update(
            {
                "postDays": _env_int("FSR_RETENTION_POST_DAYS", generic or 365),
                "auditDays": _env_int("FSR_RETENTION_AUDIT_DAYS", generic or 730),
                "exportDays": _env_int("FSR_RETENTION_EXPORT_DAYS", generic or 30),
            }
        )
    never_delete = [
        "events",
        "event_revisions",
        "referenced_posts_and_evidence",
        "reports",
        "report_editions",
        "answers",
        "analysis_runs",
        "backups",
        "restore_drills",
    ]
    try:
        hold = db.scalar(select(AppSetting).where(AppSetting.key == HELD_RETENTION_KEY))
        if hold is not None and bool((hold.value or {}).get("enabled")):
            audit(
                db,
                actor_id=None,
                action="maintenance.retention",
                object_type="system",
                object_id=PROTECTED_AUDIT_OBJECT,
                result="skipped",
                diff={"reason": "retention_hold", "policy": policies},
            )
            db.commit()
            return {"status": "held", "reason": "retention_hold", "deleted": {}, "policiesDays": policies}

        deleted: Dict[str, int] = {}
        session_cutoff = moment - timedelta(days=policies["sessionGraceDays"])
        result = db.execute(
            delete(SessionModel).where(
                or_(
                    SessionModel.expires_at < session_cutoff,
                    and_(
                        SessionModel.revoked_at.is_not(None),
                        SessionModel.revoked_at < session_cutoff,
                    ),
                )
            )
        )
        deleted["sessions"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.expires_at < moment - timedelta(days=policies["idempotencyGraceDays"])
            )
        )
        deleted["idempotencyKeys"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(Reading).where(Reading.updated_at < moment - timedelta(days=policies["readingsDays"]))
        )
        deleted["readings"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(InboxItem).where(
                InboxItem.read_at.is_not(None),
                InboxItem.read_at < moment - timedelta(days=policies["inboxReadDays"]),
            )
        )
        deleted["inboxItems"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(OutboxEvent).where(
                OutboxEvent.status.in_(("done", "sent", "completed", "failed")),
                OutboxEvent.created_at < moment - timedelta(days=policies["outboxDays"]),
            )
        )
        deleted["outboxEvents"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(AuditLog).where(
                AuditLog.created_at < moment - timedelta(days=policies["auditDays"])
            )
        )
        deleted["auditLogs"] = max(0, result.rowcount or 0)
        result = db.execute(
            delete(ReportExport).where(
                ReportExport.created_at < moment - timedelta(days=policies["exportDays"])
            )
        )
        deleted["reportExports"] = max(0, result.rowcount or 0)

        # Original posts are only removed when no evidence chain, report input, task/impact
        # conclusion, answer citation, event link, or monitor observation still depends on them.
        post_cutoff = moment - timedelta(days=policies["postDays"])
        event_evidence_ids = set(db.scalars(select(EventEvidence.evidence_id)).all())
        cited_evidence_ids = set(db.scalars(select(Citation.evidence_id)).all())
        monitor_evidence_ids = set(db.scalars(select(MonitorDiff.evidence_id).where(MonitorDiff.evidence_id.is_not(None))).all())
        report_ref_ids = set()
        for edition in db.scalars(select(ReportEdition)).all():
            for ref in edition.input_refs or []:
                if isinstance(ref, dict) and ref.get("id"):
                    report_ref_ids.add(str(ref["id"]))
                elif isinstance(ref, str):
                    report_ref_ids.add(ref)
        task_ref_ids = set()
        for task in db.scalars(select(Task)).all():
            task_ref_ids.update(str(item) for item in (task.evidence_ids or []))
        impact_ref_ids = set()
        for impact in db.scalars(select(Impact)).all():
            impact_ref_ids.update(str(item) for item in (impact.evidence_ids or []))
        protected_ids = event_evidence_ids | cited_evidence_ids | monitor_evidence_ids | report_ref_ids | task_ref_ids | impact_ref_ids
        deleted_posts = 0
        deleted_post_evidence = 0
        candidates = db.scalars(select(Post).where(Post.created_at < post_cutoff)).all()
        for post in candidates:
            evidence_ids = set(db.scalars(select(Evidence.id).where(Evidence.post_id == post.id)).all())
            if post.id in protected_ids or (evidence_ids & protected_ids):
                continue
            if evidence_ids:
                db.execute(delete(Evidence).where(Evidence.id.in_(evidence_ids)))
                deleted_post_evidence += len(evidence_ids)
            db.execute(delete(SearchChunk).where(SearchChunk.object_type == "post", SearchChunk.object_id == post.id))
            db.execute(delete(PostRevision).where(PostRevision.post_id == post.id))
            db.execute(delete(Post).where(Post.id == post.id))
            deleted_posts += 1
        deleted["posts"] = deleted_posts
        deleted["postEvidence"] = deleted_post_evidence

        audit(
            db,
            actor_id=None,
            action="maintenance.retention",
            object_type="system",
            object_id=PROTECTED_AUDIT_OBJECT,
            result="ok",
            diff={"deleted": deleted, "policiesDays": policies, "notAutoDeleted": never_delete},
        )
        db.commit()
        return {
            "status": "ok",
            "deleted": deleted,
            "policiesDays": policies,
            "notAutoDeleted": never_delete,
        }
    finally:
        db.close()


def run_restore_drill(backup_id: Optional[str] = None, *, now: Any = None) -> Dict[str, Any]:
    """非破坏性校验备份清单文件（存在/大小/校验和/JSON）；不执行恢复，不修改业务数据。"""
    moment = _parse_now(now)
    settings = get_settings()
    db = app_db.SessionLocal()
    try:
        backup: Optional[Backup]
        if backup_id:
            backup = db.get(Backup, backup_id)
        else:
            backup = db.scalar(select(Backup).order_by(Backup.created_at.desc()).limit(1))
        checks: Dict[str, Any] = {
            "mode": "artifact_verification",
            "dataOverwritten": False,
            "isolatedRestoreExecuted": False,
            "backupFound": backup is not None,
        }
        if backup is None:
            status = "failed"
            checks["reason"] = "backup_not_found" if backup_id else "no_backup_record"
        else:
            manifest = dict(backup.manifest or {})
            checks.update(
                {
                    "backupId": backup.id,
                    "backupStatus": backup.status,
                    "checksumPresent": bool(backup.checksum),
                    "manifestPresent": bool(manifest),
                    "manifestSchemaVersion": manifest.get("schemaVersion") or manifest.get("alembicRevision"),
                    "sizeBytes": int(backup.size_bytes or 0),
                }
            )
            artifact = backup_service.verify_backup_artifact(backup, settings.storage_dir)
            checks.update({
                "artifactOk": artifact["ok"],
                "artifactFilePresent": artifact["filePresent"],
                "artifactSizeBytes": artifact["sizeBytes"],
                "artifactChecks": artifact["checks"],
            })
            ok = (
                backup.status in ("completed", "verified")
                and bool(backup.checksum)
                and bool(manifest)
                and int(backup.size_bytes or 0) > 0
                and artifact["ok"]
            )
            status = "completed" if ok else "failed"
            if not ok:
                checks["reason"] = "backup_artifact_invalid"
        drill = RestoreDrill(
            backup_id=backup.id if backup is not None else None,
            status=status,
            checks=checks,
            performed_by=None,
            finished_at=moment,
            created_at=moment,
            updated_at=moment,
        )
        db.add(drill)
        db.flush()
        audit(
            db,
            actor_id=None,
            action="ops.restore_drill",
            object_type="restore_drill",
            object_id=drill.id,
            result="ok" if status == "completed" else "failed",
            diff={
                "backupId": backup.id if backup is not None else None,
                "status": status,
                "dataOverwritten": False,
                "artifactVerified": status == "completed",
                "recordOnly": True,
            },
        )
        db.commit()
        return {
            "status": status,
            "drillId": drill.id,
            "backupId": backup.id if backup is not None else None,
            "recordOnly": True,
            "artifactVerified": status == "completed",
            "checks": checks,
        }
    finally:
        db.close()
