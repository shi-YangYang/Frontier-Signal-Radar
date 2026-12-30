from __future__ import annotations

import re
from datetime import timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    decode_cursor,
    encode_cursor,
    found_or_404,
    idempotent,
    iso,
    limit_param,
    parse_bool,
    parse_dt,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, utcnow
from ..domain import (
    can_manage_rule,
    current_revision,
    notify_user,
    readable_event_by_id,
)
from ..models import (
    Channel,
    Delivery,
    DeliveryReceipt,
    Event,
    EventRevision,
    InboxItem,
    Preference,
    Rule,
    RuleRevision,
    Scope,
    Thread,
    User,
)
from ..policy import can_action, can_read, readable_condition
from ..security import ApiError, get_current_user
from ..serializers import delivery_dict, inbox_item_dict, rule_dict
from ..services import delivery as delivery_service
from ..services import rules_engine, runtime_policy
from ..services.rules_engine import RuleValidationError, validate_predicate

router = APIRouter()
RULE_KINDS = {"in_app", "webhook", "feishu", "wecom", "dingtalk", "bark", "email"}
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
REASON_EXPLANATIONS = {
    "alreadySent": "相同事件修订已发送过，不重复提醒。",
    "daily_limit": "超过每日即时提醒限额，已进入摘要，不占用即时名额。",
    "quiet": "处于静默时段，合并为恢复后的一份摘要。",
    "no_access": "发前再次鉴权失败，收件人当前不可读该内容。",
    "content_suppressed": "内容已撤回、合并或抑制，不发送。",
    "channel_unavailable": "渠道未启用或不可用，未发送。",
    "external_not_sent": "外部渠道未启用、未审批或外部投递总开关未开启，未创建投递。",
    "no_recipient": "目标范围内没有可接收的活跃成员。",
}


def _default_action_scope(db: DBSession, user, action: str) -> Optional[str]:
    for m in sorted(user.memberships, key=lambda x: 0) if hasattr(user, "memberships") and isinstance(user.memberships, list) else []:
        pass
    from ..policy import user_memberships

    for m in user_memberships(db, user.id):
        if can_action(db, user, m.scope_id, action):
            return m.scope_id
    if "admin" in (user.roles or []):
        company = db.get(Scope, "company") or db.scalar(select(Scope).where(Scope.kind == "company"))
        if company is not None:
            return company.id
    return None


def _normalize_quiet(quiet: Any) -> dict:
    if quiet is None:
        return {}
    if not isinstance(quiet, dict):
        raise validation_error("quiet", "quiet 必须是对象。", "type_error")
    if not quiet:
        return {}
    start = quiet.get("from") or quiet.get("start") or quiet.get("quietStart")
    end = quiet.get("to") or quiet.get("end") or quiet.get("quietEnd")
    if not start and not end:
        return {}
    if not start or not end:
        raise validation_error("quiet", "静默时段需同时提供开始与结束时间（HH:MM）。", "required")
    if not HHMM_RE.match(str(start)) or not HHMM_RE.match(str(end)):
        raise validation_error("quiet", "静默时间格式必须是 HH:MM。", "format")
    return {"from": str(start), "to": str(end)}


def _validate_timezone(value: Any, field: str = "timezone") -> str:
    tz = str(value or "Asia/Shanghai").strip()
    try:
        ZoneInfo(tz)
    except Exception:
        raise validation_error(field, "时区无效，请使用 IANA 时区名。", "invalid")
    return tz


def _prepare_destinations(db: DBSession, user, scope_id: str, destinations: Any) -> List[dict]:
    items = delivery_service.normalize_destinations(destinations)
    if not items:
        channel = db.scalar(
            select(Channel).where(Channel.scope_id == scope_id, Channel.kind == "in_app", Channel.enabled == True).order_by(Channel.created_at.asc())  # noqa: E712
        )
        items = [{"kind": "in_app", "channelId": channel.id if channel else None}]
    prepared = []
    external_delivery_enabled = runtime_policy.external_delivery_status(db)["enabled"]
    for dest in items:
        kind = str(dest.get("kind") or "in_app")
        if kind not in RULE_KINDS:
            raise validation_error("destinations", f"不支持的渠道类型：{kind}", "invalid")
        channel = None
        if dest.get("channelId"):
            channel = db.get(Channel, str(dest["channelId"]))
            if channel is None:
                raise validation_error("destinations", "指定的通知渠道不存在。", "invalid")
            if not can_read(db, user, scope_id=channel.scope_id, classification="internal", object_type="channel", object_id=channel.id):
                raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
            if channel.kind != kind:
                # `in_app` destinations sometimes omit the channel and reference the scope default,
                # but an explicit channel of a different kind is a configuration error.
                raise validation_error("destinations", "通知渠道类型与目标 kind 不一致。", "invalid")
        if kind != "in_app":
            # External destinations must be explicitly configured, enabled and approved.
            if channel is None or not channel.enabled or not channel.approved or not external_delivery_enabled:
                raise ApiError(
                    422, "DESTINATION_NOT_APPROVED",
                    "外部渠道未启用、未审批或未开启外部投递开关，不能作为发送目标；可先保存为站内通知。",
                )
        recipient = dest.get("recipientUserId")
        if recipient and db.get(User, str(recipient)) is None:
            raise validation_error("destinations", "收件人不存在。", "invalid")
        prepared.append({"kind": kind, "channelId": channel.id if channel else None, "recipientUserId": str(recipient) if recipient else None, "label": dest.get("label")})
    return prepared


def _rule_access(db: DBSession, user, rule_id: str) -> Rule:
    rule = found_or_404(db.get(Rule, rule_id))
    if not can_read(db, user, scope_id=rule.scope_id, classification=rule.classification, owner_id=rule.owner_id, object_type="rule", object_id=rule.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return rule


def _rule_stats(db: DBSession, rule_id: str) -> dict:
    rows = db.scalars(select(Delivery).where(Delivery.rule_id == rule_id)).all()
    by_state: Dict[str, int] = {}
    by_kind: Dict[str, int] = {}
    for row in rows:
        by_state[row.state] = by_state.get(row.state, 0) + 1
        by_kind[row.kind] = by_kind.get(row.kind, 0) + 1
    return {"deliveryCount": len(rows), "byState": by_state, "byKind": by_kind}


def _rule_payload(db: DBSession, rule: Rule) -> dict:
    data = rule_dict(db, rule)
    data["stats"] = _rule_stats(db, rule.id)
    data["destinationKinds"] = [d.get("kind") for d in delivery_service.normalize_destinations(rule.destinations)]
    return data


@router.get("/rules")
def list_rules(
    request: Request,
    scopeId: Optional[str] = None,
    enabled: Optional[bool] = None,
    status: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    stmt = select(Rule).where(readable_condition(Rule, db, user))
    if scopeId:
        stmt = stmt.where(Rule.scope_id == scopeId)
    if enabled is not None:
        stmt = stmt.where(Rule.enabled == bool(enabled))
    if status:
        stmt = stmt.where(Rule.status == status)
    rows = db.scalars(stmt.order_by(Rule.updated_at.desc())).all()
    return wrap({"items": [_rule_payload(db, r) for r in rows], "total": len(rows)}, request)


@router.get("/channels")
def list_rule_channels(
    request: Request,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    """Approved, enabled and readable channels that may be used as rule destinations."""
    rows = db.scalars(
        select(Channel)
        .where(Channel.enabled == True, Channel.approved == True)  # noqa: E712
        .order_by(Channel.kind.asc(), Channel.name.asc(), Channel.created_at.asc())
    ).all()
    items = []
    for channel in rows:
        if not can_read(
            db, user, scope_id=channel.scope_id, classification="internal",
            object_type="channel", object_id=channel.id,
        ):
            continue
        items.append({
            "id": channel.id,
            "kind": channel.kind,
            "name": channel.name,
            "scopeId": channel.scope_id,
            "external": channel.kind != "in_app",
        })
    return wrap({
        "items": items,
        "total": len(items),
        "externalDeliveryEnabled": runtime_policy.external_delivery_status(db)["enabled"],
    }, request)


@router.post("/rules/preview")
def preview_rule_endpoint(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    rule_id = pick(data, "ruleId", "rule_id")
    rule_obj: Optional[Rule] = None
    if rule_id:
        rule_obj = _rule_access(db, user, str(rule_id))
    rule_inline = data.get("rule") if isinstance(data.get("rule"), dict) else {}
    predicate = data.get("predicate") if "predicate" in data else (rule_obj.predicate if rule_obj is not None else rule_inline.get("predicate"))
    if predicate is None:
        raise validation_error("predicate", "请提供 ruleId 或 predicate。", "required")
    try:
        validate_predicate(predicate)
    except RuleValidationError as exc:
        raise ApiError(422, "PREDICATE_INVALID", str(exc), [{"field": "predicate", "message": str(exc), "code": "invalid"}])
    scope_id = pick(data, "scopeId", "scope_id") or (rule_obj.scope_id if rule_obj is not None else None)
    if scope_id:
        scope = db.get(Scope, scope_id)
        if scope is None or not can_read(db, user, scope_id=scope_id, classification="internal"):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    else:
        scope_id = _default_action_scope(db, user, "rule:own")
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    tz = _validate_timezone(pick(data, "timezone", default=(rule_obj.timezone if rule_obj is not None else (rule_inline.get("timezone") or (pref.timezone if pref else get_settings().timezone)))))
    quiet_raw = data.get("quiet") if "quiet" in data else (rule_obj.quiet if rule_obj is not None else rule_inline.get("quiet"))
    quiet = _normalize_quiet(quiet_raw)
    daily_limit = parse_int(
        pick(data, "dailyLimit", "daily_limit", default=(rule_obj.daily_limit if rule_obj is not None else (rule_inline.get("dailyLimit") or rule_inline.get("daily_limit") or 10))),
        "dailyLimit", default=10, minimum=0, maximum=1000,
    )
    lookback = parse_int(pick(data, "lookbackDays", "lookback_days"), "lookbackDays", default=7, minimum=1, maximum=90) or 7
    now = parse_dt(pick(data, "now"), "now") or utcnow()
    cutoff = now - timedelta(days=lookback)
    events = db.scalars(
        select(Event).where(
            readable_condition(Event, db, user), Event.status == "active", Event.merged_into_id.is_(None),
            Event.verification != "withdrawn",
        )
    ).all()
    eligible = []
    for event in events:
        ts = event.first_published_at
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts >= cutoff and ts <= now + timedelta(days=1):
            eligible.append(event)
    docs = delivery_service.build_event_documents(db, user, eligible, now=now)
    preview_config = {
        "predicate": predicate,
        "timezone": tz,
        "quiet": quiet,
        "daily_limit": daily_limit if daily_limit is not None else 10,
    }
    try:
        result = rules_engine.preview_rule(rule=preview_config, documents=docs, now=now, already_sent_keys=set())
    except RuleValidationError as exc:
        raise ApiError(422, "PREDICATE_INVALID", str(exc), [{"field": "predicate", "message": str(exc), "code": "invalid"}])
    result.update({
        "sent": 0,
        "dryRun": True,
        "written": 0,
        "sideEffects": 0,
        "ruleId": rule_obj.id if rule_obj is not None else None,
        "scopeId": scope_id,
        "lookbackDays": lookback,
        "evaluatedEvents": len(docs),
        "explanations": REASON_EXPLANATIONS,
    })
    return {"data": result, "meta": {"traceId": getattr(request.state, "trace_id", None), "asOf": iso(now), "nextCursor": None}}


@router.post("/rules")
def create_rule(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "规则名称", 200)
    scope_id = pick(data, "scopeId", "scope_id") or _default_action_scope(db, user, "rule:own")
    if not scope_id:
        raise validation_error("scopeId", "请选择规则所属范围。", "required")
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not (can_action(db, user, scope_id, "rule:own") or "admin" in (user.roles or [])):
        raise ApiError(403, "FORBIDDEN", "需要该范围的通知规则权限。")
    predicate = data.get("predicate")
    if predicate is None:
        raise validation_error("predicate", "predicate 不能为空。", "required")
    try:
        validate_predicate(predicate)
    except RuleValidationError as exc:
        raise ApiError(422, "PREDICATE_INVALID", str(exc), [{"field": "predicate", "message": str(exc), "code": "invalid"}])
    mode = str(data.get("mode") or "event")
    if mode not in ("event", "post"):
        raise validation_error("mode", "mode 必须是 event 或 post。", "invalid")
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    tz = _validate_timezone(data.get("timezone") or (pref.timezone if pref else "Asia/Shanghai"))
    quiet = _normalize_quiet(data.get("quiet") if "quiet" in data else {"from": "22:00", "to": "08:00"})
    daily_limit = parse_int(pick(data, "dailyLimit", "daily_limit"), "dailyLimit", default=10, minimum=0, maximum=1000)
    destinations = _prepare_destinations(db, user, scope_id, data.get("destinations"))
    enabled = parse_bool(data.get("enabled"), False)

    def handler():
        rule = Rule(
            name=name, owner_id=user.id, scope_id=scope_id,
            classification=data.get("classification") or ("restricted" if scope.kind == "project" else "internal"),
            mode=mode, predicate=predicate, destinations=destinations, timezone=tz, quiet=quiet,
            daily_limit=daily_limit if daily_limit is not None else 10, enabled=enabled,
            status="enabled" if enabled else "draft", version=1,
        )
        db.add(rule)
        db.flush()
        db.add(RuleRevision(rule_id=rule.id, rev=1, predicate=predicate, destinations=destinations, changed_by=user.id))
        audit_event(db, request, user, "rule.create", "rule", rule.id, scope_id=scope_id, diff={"name": name, "mode": mode, "enabled": enabled, "version": 1})
        db.commit()
        return wrap(_rule_payload(db, rule), request), 201

    return idempotent(db, user, request, "rule.create", data, handler)


@router.get("/rules/{rule_id}")
def get_rule(rule_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    rule = _rule_access(db, user, rule_id)
    return wrap(_rule_payload(db, rule), request)


@router.patch("/rules/{rule_id}")
def update_rule(
    rule_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    rule = _rule_access(db, user, rule_id)
    if not can_manage_rule(db, user, rule):
        raise ApiError(403, "FORBIDDEN", "只有规则所有者、审核人、团队负责人或管理员可以修改规则。")
    expected = pick(data, "expectedVersion", "expected_version")
    if expected is not None and int(expected) != int(rule.version):
        raise ApiError(409, "VERSION_CONFLICT", "规则已被更新，请刷新后重试。", currentVersion=rule.version)

    def handler():
        changed = []
        new_predicate = rule.predicate or {}
        new_destinations = rule.destinations or []
        if "name" in data:
            rule.name = require_text(data, "name", "规则名称", 200)
            changed.append("name")
        if "predicate" in data:
            try:
                validate_predicate(data["predicate"])
            except RuleValidationError as exc:
                raise ApiError(422, "PREDICATE_INVALID", str(exc), [{"field": "predicate", "message": str(exc), "code": "invalid"}])
            rule.predicate = data["predicate"]
            new_predicate = rule.predicate
            changed.append("predicate")
        if "destinations" in data:
            rule.destinations = _prepare_destinations(db, user, rule.scope_id, data["destinations"])
            new_destinations = rule.destinations
            changed.append("destinations")
        if "mode" in data:
            if data["mode"] not in ("event", "post"):
                raise validation_error("mode", "mode 必须是 event 或 post。", "invalid")
            rule.mode = data["mode"]
            changed.append("mode")
        if "timezone" in data:
            rule.timezone = _validate_timezone(data["timezone"])
            changed.append("timezone")
        if "quiet" in data:
            rule.quiet = _normalize_quiet(data["quiet"])
            changed.append("quiet")
        if "dailyLimit" in data or "daily_limit" in data:
            rule.daily_limit = parse_int(pick(data, "dailyLimit", "daily_limit"), "dailyLimit", default=rule.daily_limit, minimum=0, maximum=1000) or 0
            changed.append("dailyLimit")
        status_in = data.get("status")
        if status_in is not None:
            if status_in not in ("draft", "enabled", "paused", "archived"):
                raise validation_error("status", "status 必须是 draft、enabled、paused 或 archived。", "invalid")
            rule.status = status_in
            rule.enabled = status_in == "enabled"
            changed.append("status")
        if "enabled" in data:
            enabled = parse_bool(data["enabled"])
            rule.enabled = enabled
            if status_in is None:
                if enabled:
                    rule.status = "enabled"
                elif rule.status in ("enabled", "paused"):
                    rule.status = "paused"
                else:
                    rule.status = "draft"
            changed.append("enabled")
        if not changed:
            raise validation_error("body", "没有可更新的字段。", "empty")
        cancelled_pending = 0
        if not rule.enabled:
            for pending in db.scalars(
                select(Delivery).where(
                    Delivery.rule_id == rule.id, Delivery.state.in_(["pending", "scheduled", "retry_wait"])
                )
            ).all():
                pending.state = "cancelled"
                pending.last_error = "规则已暂停或关闭，待发内容已取消。"
                cancelled_pending += 1
        rule.version = int(rule.version or 0) + 1
        db.add(RuleRevision(rule_id=rule.id, rev=rule.version, predicate=new_predicate, destinations=new_destinations, changed_by=user.id))
        audit_event(db, request, user, "rule.update", "rule", rule.id, scope_id=rule.scope_id, diff={"fields": changed, "version": rule.version, "enabled": rule.enabled, "status": rule.status, "cancelledPending": cancelled_pending})
        db.commit()
        return wrap(_rule_payload(db, rule), request), 200

    return idempotent(db, user, request, f"rule.update:{rule.id}", data, handler)


@router.get("/rules/{rule_id}/matches")
def rule_matches(rule_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    rule = _rule_access(db, user, rule_id)
    rows = db.scalars(select(Delivery).where(Delivery.rule_id == rule.id).order_by(Delivery.created_at.desc()).limit(30)).all()
    items = []
    for row in rows:
        reason = row.reason or {}
        event = db.get(Event, row.event_id) if row.event_id else None
        event_title = None
        if event is not None:
            resolved = readable_event_by_id(db, user, event.id)
            if resolved is not None:
                event_title = resolved.headline
        items.append({
            "id": row.id,
            "deliveryId": row.id,
            "eventId": row.event_id,
            "eventTitle": event_title,
            "kind": row.kind,
            "state": row.state,
            "eventRevision": row.event_rev,
            "ruleIds": reason.get("ruleIds") or ([rule.id] if row.rule_id else []),
            "matchedReasons": reason.get("reasons") or [],
            "suppressReason": reason.get("digestReason"),
            "suppressed": row.kind == "digest",
            "scheduledFor": iso(row.scheduled_for),
            "createdAt": iso(row.created_at),
        })
    return wrap({
        "ruleId": rule.id,
        "items": items,
        "total": len(items),
        "reasonsSummary": rule_stats_reasons(rows),
        "explanations": REASON_EXPLANATIONS,
        "noExternalSend": True,
        "note": "列表展示最近投递与摘要记录；抑制原因见说明，所有项目均可在站内处理，不进行真实外部外发。",
    }, request)


def rule_stats_reasons(rows: List[Delivery]) -> dict:
    summary: Dict[str, int] = {}
    for row in rows:
        for entry in (row.reason or {}).get("reasons", []) or []:
            pass
    for row in rows:
        digest_reason = (row.reason or {}).get("digestReason")
        if digest_reason:
            summary[digest_reason] = summary.get(digest_reason, 0) + 1
    return summary


@router.post("/rules/{rule_id}/evaluate")
def evaluate_rule(
    rule_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    rule = _rule_access(db, user, rule_id)
    if not can_manage_rule(db, user, rule):
        raise ApiError(403, "FORBIDDEN", "只有规则所有者、审核人、团队负责人或管理员可以评估规则。")
    now = parse_dt(pick(data, "now"), "now") or utcnow()
    lookback = pick(data, "lookbackDays", "lookback_days")

    def handler():
        stmt = select(Event).where(
            readable_condition(Event, db, user), Event.status == "active", Event.merged_into_id.is_(None),
            Event.verification != "withdrawn",
        )
        events = list(db.scalars(stmt).all())
        if lookback is not None:
            days = parse_int(lookback, "lookbackDays", default=7, minimum=1, maximum=3650) or 7
            cutoff = now - timedelta(days=days)
            events = [e for e in events if e.first_published_at and (e.first_published_at.replace(tzinfo=timezone.utc) if e.first_published_at.tzinfo is None else e.first_published_at) >= cutoff]
        docs = delivery_service.build_event_documents(db, user, events, now=now)
        summary = delivery_service.evaluate_rule_for_events(db, rule, docs, now=now, actor_id=user.id, commit=False)
        audit_event(
            db, request, user, "rule.evaluate", "rule", rule.id, scope_id=rule.scope_id,
            diff={
                k: summary.get(k)
                for k in (
                    "matched", "immediate", "deferred", "digest", "suppressed", "deduplicated",
                    "delivered", "scheduled", "externalScheduled", "externalSkipped",
                )
            },
        )
        db.commit()
        summary["evaluatedEvents"] = len(docs)
        summary["dryRun"] = False
        return wrap(summary, request), 200

    return idempotent(db, user, request, f"rule.evaluate:{rule.id}", data, handler)


# ---------------------------------------------------------------------------
# Inbox and deliveries
# ---------------------------------------------------------------------------


def _inbox_visible(db: DBSession, user, item: InboxItem) -> bool:
    if item.event_id:
        return readable_event_by_id(db, user, item.event_id) is not None
    reason = item.reason or {}
    obj_type = reason.get("objectType")
    obj_id = reason.get("objectId")
    if obj_type == "report" and obj_id:
        from ..models import Report

        return db.get(Report, obj_id) is not None
    return True


def _inbox_for_user(db: DBSession, user) -> List[InboxItem]:
    return list(db.scalars(select(InboxItem).where(InboxItem.user_id == user.id).order_by(InboxItem.created_at.desc(), InboxItem.id.desc())).all())


@router.get("/inbox")
def list_inbox(
    request: Request,
    kind: Optional[str] = None,
    unread: Optional[bool] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=50)
    all_items = _inbox_for_user(db, user)
    visible = [i for i in all_items if _inbox_visible(db, user, i)]
    unread_count = sum(1 for i in visible if i.read_at is None)
    if kind:
        visible = [i for i in visible if i.kind == kind]
    if unread is not None:
        visible = [i for i in visible if (i.read_at is None) == bool(unread)]
    offset = 0
    cursor_data = decode_cursor(cursor)
    if cursor_data is not None:
        if cursor_data.get("v") != 1 or cursor_data.get("pv") != user.policy_version:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载收件箱。")
        offset = int(cursor_data.get("offset") or 0)
    total = len(visible)
    page = visible[offset:offset + limit_value]
    next_cursor = encode_cursor({"v": 1, "pv": user.policy_version, "offset": offset + limit_value}) if offset + limit_value < total else None
    last_id = visible[0].id if visible else None
    return wrap({
        "items": [inbox_item_dict(i) for i in page],
        "total": total,
        "unreadCount": unread_count,
        "lastItemId": last_id,
        "snapshot": last_id,
        "nextCursor": next_cursor,
    }, request, next_cursor)


@router.post("/inbox/read")
def mark_inbox_read(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    all_items = _inbox_for_user(db, user)
    # Newest first ordering is used consistently for snapshot boundaries and list display.
    visible = [i for i in all_items if _inbox_visible(db, user, i)]
    targets: Dict[str, InboxItem] = {}
    snapshot_info: Dict[str, Any] = {}
    ids = data.get("ids")
    snapshot = data.get("snapshot")
    if ids is not None:
        if not isinstance(ids, list):
            raise validation_error("ids", "ids 必须是数组。", "type_error")
        by_id = {i.id: i for i in all_items}
        for item_id in ids:
            if str(item_id) in by_id:
                targets[str(item_id)] = by_id[str(item_id)]
    if snapshot is not None:
        if snapshot is True or snapshot == "all":
            for item in visible:
                targets[item.id] = item
            snapshot_info = {"type": "all", "count": len(visible)}
        elif isinstance(snapshot, str):
            by_id = {i.id: i for i in all_items}
            boundary = by_id.get(snapshot)
            if boundary is None:
                raise validation_error("snapshot", "已读快照无效或不属于当前用户。", "invalid_snapshot")
            ordered = sorted(visible, key=lambda i: (i.created_at, i.id), reverse=True)
            boundary_index = next((idx for idx, item in enumerate(ordered) if item.id == boundary.id), len(ordered) - 1)
            for item in ordered[boundary_index:]:
                targets[item.id] = item
            snapshot_info = {"type": "item", "boundaryId": boundary.id, "count": len(targets)}
        elif isinstance(snapshot, list):
            by_id = {i.id: i for i in all_items}
            for item_id in snapshot:
                if str(item_id) in by_id:
                    targets[str(item_id)] = by_id[str(item_id)]
            snapshot_info = {"type": "ids", "count": len(snapshot)}
        elif isinstance(snapshot, dict):
            boundary_id = snapshot.get("beforeId") or snapshot.get("snapshotId") or snapshot.get("lastItemId")
            cutoff = parse_dt(snapshot.get("cutoff") or snapshot.get("beforeCreatedAt"), "snapshot") if (snapshot.get("cutoff") or snapshot.get("beforeCreatedAt")) else None
            if boundary_id:
                by_id = {i.id: i for i in all_items}
                boundary = by_id.get(str(boundary_id))
                if boundary is None:
                    raise validation_error("snapshot", "已读快照无效或不属于当前用户。", "invalid_snapshot")
                ordered = sorted(visible, key=lambda i: (i.created_at, i.id), reverse=True)
                boundary_index = next((idx for idx, item in enumerate(ordered) if item.id == boundary.id), None)
                if boundary_index is not None:
                    for item in ordered[boundary_index:]:
                        targets[item.id] = item
                else:
                    for item in ordered:
                        if item.created_at <= boundary.created_at:
                            targets[item.id] = item
                snapshot_info = {"type": "item", "boundaryId": boundary.id, "count": len(targets)}
            elif cutoff is not None:
                for item in visible:
                    ts = item.created_at.replace(tzinfo=timezone.utc) if item.created_at.tzinfo is None else item.created_at
                    if ts <= cutoff:
                        targets[item.id] = item
                snapshot_info = {"type": "time", "cutoff": iso(cutoff), "count": len(targets)}
            else:
                raise validation_error("snapshot", "snapshot 参数无效。", "invalid_snapshot")
        else:
            raise validation_error("snapshot", "snapshot 参数无效。", "invalid_snapshot")
    if ids is None and snapshot is None:
        # Empty body marks only items that exist at this moment; it is equivalent to a snapshot=all at call time.
        for item in visible:
            targets[item.id] = item
        snapshot_info = {"type": "all", "count": len(visible)}
    now = utcnow()
    marked = []
    for item in targets.values():
        if item.read_at is None:
            item.read_at = now
            marked.append(item.id)
    snapshot_info["maxMarkedId"] = marked[0] if marked else None
    db.commit()
    remaining_unread = len([i for i in _inbox_for_user(db, user) if i.read_at is None and _inbox_visible(db, user, i)])
    return wrap({"updated": len(marked), "markedIds": marked, "readAt": iso(now), "snapshot": snapshot_info, "unreadCount": remaining_unread}, request)


def _load_delivery(db: DBSession, user, delivery_id: str) -> tuple:
    delivery = found_or_404(db.get(Delivery, delivery_id))
    is_recipient = delivery.recipient_user_id is not None and delivery.recipient_user_id == user.id
    is_admin = "admin" in (user.roles or [])
    if not (is_recipient or is_admin):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return delivery, is_recipient, is_admin


@router.get("/deliveries/{delivery_id}")
def get_delivery(delivery_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    delivery, is_recipient, is_admin = _load_delivery(db, user, delivery_id)
    data = delivery_dict(db, delivery, redact_content=not is_recipient)
    data["redacted"] = not is_recipient
    if not is_recipient:
        data["note"] = "管理员查看非本人收件箱时已脱敏，不返回完整 Webhook、密钥或受限正文。"
    return wrap(data, request)


@router.post("/deliveries/{delivery_id}/retry")
def retry_delivery(
    delivery_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    delivery, is_recipient, is_admin = _load_delivery(db, user, delivery_id)
    if delivery.state == "unknown":
        raise ApiError(409, "DELIVERY_STATE_UNKNOWN", "投递结果未知，必须先核对渠道回执，不能盲目重试。")
    if delivery.state not in ("failed", "retry_wait", "dead"):
        raise ApiError(409, "INVALID_DELIVERY_STATE", "当前投递状态不可重试。")

    def handler():
        now = utcnow()
        previous_state = delivery.state
        recipient = db.get(User, delivery.recipient_user_id) if delivery.recipient_user_id else None
        channel = db.get(Channel, delivery.channel_id) if delivery.channel_id else None
        if recipient is None or recipient.status != "active":
            raise ApiError(403, "NO_ACCESS", "收件人已停用，不能重试投递。")
        if delivery.event_id:
            event = readable_event_by_id(db, recipient, delivery.event_id)
            if event is None:
                delivery.state = "cancelled"
                delivery.last_error = "收件人已无权查看该内容，重试已取消。"
                raw_event = db.get(Event, delivery.event_id)
                audit_event(db, request, user, "delivery.retry", "delivery", delivery.id, scope_id=raw_event.scope_id if raw_event else None, result="denied", diff={"previousState": previous_state, "state": "cancelled", "reason": "no_access"})
                db.commit()
                raise ApiError(403, "NO_ACCESS", "收件人已无权查看该内容，重试已取消。")
        queued_external = channel is None or channel.kind != "in_app"
        if queued_external:
            if channel is None or not channel.enabled or not channel.approved or not runtime_policy.external_delivery_status(db)["enabled"]:
                raise ApiError(409, "CHANNEL_NOT_APPROVED", "外部渠道未启用、未审批或未开启外部投递；未执行重试。")
            delivery.state = "pending"
            delivery.next_attempt_at = now
            delivery.last_error = None
            db.add(DeliveryReceipt(
                delivery_id=delivery.id, state="pending",
                receipt={"channel": str(channel.kind or ""), "queued": True, "retriedBy": user.id},
            ))
        else:
            delivery.state = "delivered"
            delivery.delivered_at = now
            delivery.next_attempt_at = None
            delivery.last_error = None
            delivery.attempt_count = int(delivery.attempt_count or 0) + 1
            db.add(DeliveryReceipt(delivery_id=delivery.id, state="delivered", receipt={"channel": "in_app", "mock": True, "retriedBy": user.id}))
            if delivery.event_id:
                event = readable_event_by_id(db, recipient, delivery.event_id)
                notify_user(
                    db, recipient.id, kind="update", title=event.headline if event else "投递重试成功",
                    body=(event.summary if event else "")[:2000] or "", event_id=delivery.event_id,
                    event_revision_id=delivery.event_revision_id, delivery_id=delivery.id, rule_id=delivery.rule_id,
                    dedupe_key=f"delivery:{delivery.id}:{recipient.id}",
                    reason={"ruleId": delivery.rule_id, "ruleIds": (delivery.reason or {}).get("ruleIds") or [], "retried": True},
                )
        audit_event(
            db, request, user, "delivery.retry", "delivery", delivery.id, scope_id=channel.scope_id if channel else None,
            diff={
                "previousState": previous_state,
                "state": delivery.state,
                "attemptCount": delivery.attempt_count,
                "queued": queued_external,
                "mock": not queued_external,
            },
        )
        db.commit()
        out = delivery_dict(db, delivery, redact_content=not is_recipient)
        out["redacted"] = not is_recipient
        return wrap(out, request), 200

    return idempotent(db, user, request, f"delivery.retry:{delivery.id}", data, handler)
