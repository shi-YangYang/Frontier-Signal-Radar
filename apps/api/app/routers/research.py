from __future__ import annotations

from datetime import timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    found_or_404,
    idempotent,
    iso,
    limit_param,
    optional_text,
    parse_bool,
    parse_dt,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, new_id, utcnow
from ..domain import (
    audience_can_read_object,
    auto_topic_match,
    entity_matches_event,
    event_origin_family,
    notify_user,
    readable_event_by_id,
    readable_topics,
    topics_for_event,
)
from ..models import (
    Entity,
    EntityAlias,
    EntityRelation,
    Event,
    EventEvidence,
    Evidence,
    Monitor,
    MonitorDiff,
    Observation,
    Profile,
    Scope,
    SourcePack,
    Topic,
    TopicEvent,
    TrendSnapshot,
    User,
    Watch,
)
from ..policy import can_action, can_read, readable_condition, visible_scope_ids
from ..security import ApiError, get_current_user
from ..serializers import (
    diff_dict,
    entity_dict,
    event_item,
    get_preference,
    monitor_dict,
    observation_dict,
    topic_dict,
)
from ..services import scoring

router = APIRouter()
ENTITY_TYPES = {"company", "product", "person", "technology", "topic"}
LEVELS = {"internal", "restricted"}


# ---------------------------------------------------------------------------
# Entities and compare
# ---------------------------------------------------------------------------


def _visible_entity(db: DBSession, user, entity_id: str) -> Entity:
    entity = found_or_404(db.get(Entity, entity_id))
    if not can_read(db, user, scope_id=entity.scope_id, classification=entity.classification, owner_id=entity.owner_id, object_type="entity", object_id=entity.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return entity


def _entity_alias_payload(db: DBSession, entity_id: str) -> List[str]:
    return list(db.scalars(select(EntityAlias.alias).where(EntityAlias.entity_id == entity_id)).all())


@router.get("/entities")
def list_entities(
    request: Request,
    scopeId: Optional[str] = None,
    type: Optional[str] = None,
    q: Optional[str] = None,
    parentId: Optional[str] = None,
    limit: int = 100,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=100)
    stmt = select(Entity).where(readable_condition(Entity, db, user))
    if scopeId:
        stmt = stmt.where(Entity.scope_id == scopeId)
    if type:
        stmt = stmt.where(Entity.type == type)
    if parentId:
        stmt = stmt.where(Entity.parent_id == parentId)
    rows = list(db.scalars(stmt.order_by(Entity.canonical_name.asc())).all())
    needle = (q or "").strip().lower()
    if needle:
        rows = [
            e for e in rows
            if needle in e.canonical_name.lower() or any(needle in a.lower() for a in _entity_alias_payload(db, e.id))
        ]
    return wrap({"items": [entity_dict(db, e) for e in rows[:limit_value]], "total": len(rows)}, request)


@router.post("/entities")
def create_entity(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "canonicalName", "规范名称", 200) if "canonicalName" in data else require_text(data, "name", "规范名称", 200)
    entity_type = str(data.get("type") or "company")
    if entity_type not in ENTITY_TYPES:
        raise validation_error("type", "实体类型无效。", "invalid")
    scope_id = pick(data, "scopeId", "scope_id") or "company"
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not ("admin" in (user.roles or []) or can_action(db, user, scope_id, "event:edit")):
        raise ApiError(403, "FORBIDDEN", "需要分析员或团队负责人权限。")
    parent = None
    parent_id = pick(data, "parentId", "parent_id")
    if parent_id:
        parent = _visible_entity(db, user, parent_id)
    aliases = data.get("aliases") or []
    if not isinstance(aliases, list) or any(not isinstance(a, str) for a in aliases):
        raise validation_error("aliases", "aliases 必须是字符串数组。", "type_error")
    qualifiers = data.get("qualifiers") or {}
    if not isinstance(qualifiers, dict):
        raise validation_error("qualifiers", "qualifiers 必须是对象。", "type_error")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in LEVELS:
        raise validation_error("classification", "classification 无效。", "invalid")

    def handler():
        entity = Entity(
            type=entity_type,
            canonical_name=name,
            domain=optional_text(data, "domain", max_len=255),
            qualifiers=qualifiers,
            parent_id=parent.id if parent else None,
            scope_id=scope_id,
            classification=classification,
            owner_id=user.id,
            status="active",
        )
        db.add(entity)
        db.flush()
        for alias in dict.fromkeys(a.strip() for a in aliases if a.strip()):
            db.add(EntityAlias(entity_id=entity.id, alias=alias[:200], language="zh"))
        if parent is not None:
            kind = "product" if entity.type == "product" else ("owns" if entity.type in ("company", "product") else "related")
            db.add(EntityRelation(from_entity_id=parent.id, to_entity_id=entity.id, kind=kind, meta={}))
        audit_event(db, request, user, "entity.create", "entity", entity.id, scope_id=scope_id, diff={"type": entity_type, "parentId": parent.id if parent else None})
        db.commit()
        return wrap(entity_dict(db, entity), request), 201

    return idempotent(db, user, request, "entity.create", data, handler)


@router.get("/entities/{entity_id}")
def get_entity(entity_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    entity = _visible_entity(db, user, entity_id)
    aliases = _entity_alias_payload(db, entity.id)
    children = []
    for child in db.scalars(select(Entity).where(Entity.parent_id == entity.id)).all():
        if can_read(db, user, scope_id=child.scope_id, classification=child.classification, object_type="entity", object_id=child.id):
            children.append(entity_dict(db, child))
    for relation in db.scalars(select(EntityRelation).where(EntityRelation.from_entity_id == entity.id, EntityRelation.kind.in_(["product", "owns"]))).all():
        child = db.get(Entity, relation.to_entity_id)
        if child is not None and child.id != entity.id and all(c["id"] != child.id for c in children):
            if can_read(db, user, scope_id=child.scope_id, classification=child.classification, object_type="entity", object_id=child.id):
                children.append(entity_dict(db, child))
    events = []
    rows = db.scalars(
        select(Event).where(
            readable_condition(Event, db, user), Event.status == "active", Event.merged_into_id.is_(None), Event.verification != "withdrawn"
        ).order_by(Event.first_published_at.desc())
    ).all()
    for event in rows:
        if entity_matches_event(db, entity, event):
            events.append(event)
    watches = db.scalars(select(Watch).where(Watch.user_id == user.id, Watch.target_type == "entity", Watch.target_id == entity.id)).all()
    parent = db.get(Entity, entity.parent_id) if entity.parent_id else None
    if parent is not None and not can_read(db, user, scope_id=parent.scope_id, classification=parent.classification, object_type="entity", object_id=parent.id):
        parent = None
    related = []
    for relation in db.scalars(select(EntityRelation).where(EntityRelation.from_entity_id == entity.id)).all():
        target = db.get(Entity, relation.to_entity_id)
        if target is not None and can_read(db, user, scope_id=target.scope_id, classification=target.classification, object_type="entity", object_id=target.id):
            related.append({"kind": relation.kind, "entity": entity_dict(db, target, include_aliases=False)})
    data = entity_dict(db, entity)
    data.update({
        "aliases": aliases,
        "products": children,
        "parent": entity_dict(db, parent, include_aliases=False) if parent else None,
        "timeline": [event_item(db, user, e) for e in events[:50]],
        "eventCount": len(events),
        "related": related,
        "watched": bool(watches),
        "watchMode": watches[0].mode if watches else None,
        "followed": bool(watches),
    })
    return wrap(data, request)


def _event_evidence_ids(db: DBSession, user, event: Event) -> List[str]:
    ids = []
    for ev in db.scalars(select(Evidence).join(EventEvidence, EventEvidence.evidence_id == Evidence.id).where(EventEvidence.event_id == event.id)).all():
        if can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
            ids.append(ev.id)
    return list(dict.fromkeys(ids))


def _price_cell(db: DBSession, user, entity: Entity, price_events: List[Event]) -> dict:
    monitors = db.scalars(select(Monitor).where(Monitor.entity_id == entity.id)).all()
    best = None
    monitor_ref = None
    for monitor in monitors:
        obs = db.scalar(
            select(Observation).where(Observation.monitor_id == monitor.id, Observation.field.in_(["price", "单价", "价格"])).order_by(Observation.observed_at.desc()).limit(1)
        )
        if obs is None:
            continue
        if best is None or (obs.observed_at and (best.observed_at is None or obs.observed_at > best.observed_at)):
            best = obs
            monitor_ref = monitor
    evidence_ids = []
    for event in price_events:
        evidence_ids.extend(_event_evidence_ids(db, user, event))
    if best is None or best.numeric_value is None:
        return {
            "value": None, "numericValue": None, "display": "缺失", "unit": None, "currency": None,
            "region": None, "billingPeriod": None, "taxInclusive": None, "missing": True,
            "comparable": False, "evidenceIds": list(dict.fromkeys(evidence_ids)),
            "eventIds": [e.id for e in price_events], "observationId": None, "monitorId": monitor_ref.id if monitor_ref else None,
            "observedAt": None, "note": "缺少同口径价格观测，按缺失处理，不换算、不补零。", "evidenceRef": None,
        }
    unit_parts = [p for p in (best.currency, best.unit, best.billing_period) if p]
    return {
        "value": best.numeric_value, "numericValue": best.numeric_value,
        "display": f"{best.currency or ''}{best.value}{('/' + best.billing_period) if best.billing_period else ''}".strip(),
        "unit": " / ".join(unit_parts) if unit_parts else None,
        "currency": best.currency, "region": best.region, "billingPeriod": best.billing_period,
        "taxInclusive": best.tax_inclusive, "missing": False, "comparable": True,
        "evidenceIds": list(dict.fromkeys(evidence_ids)),
        "eventIds": [e.id for e in price_events],
        "observationId": best.id, "monitorId": monitor_ref.id if monitor_ref else None,
        "observedAt": iso(best.observed_at),
        "note": "价格仅比较同币种、同单位、同计费周期、同区域与同税务口径；不推断总成本。",
        "evidenceRef": best.source_revision_id,
    }


def _count_cell(events: List[Event], unit: str = "事件", missing: bool = False) -> dict:
    return {
        "value": None if missing else len(events), "numericValue": None if missing else len(events),
        "display": "缺失" if missing else f"{len(events)} {unit}",
        "unit": unit, "missing": missing, "comparable": not missing,
        "evidenceIds": [], "eventIds": [e.id for e in events], "note": None,
    }


@router.post("/compare")
def compare_entities(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    ids = pick(data, "entityIds", "entity_ids") or []
    if not isinstance(ids, list) or len(ids) < 2 or len(ids) > 4 or len(set(ids)) != len(ids):
        raise validation_error("entityIds", "请选择 2–4 个不同实体进行对比。", "invalid")
    window = parse_int(pick(data, "windowDays", "window_days"), "windowDays", default=30, minimum=1, maximum=365) or 30
    entities = [_visible_entity(db, user, eid) for eid in ids]
    now = utcnow()
    cutoff = now - timedelta(days=window)
    events_all = list(db.scalars(
        select(Event).where(readable_condition(Event, db, user), Event.status == "active", Event.merged_into_id.is_(None), Event.verification != "withdrawn")
    ).all())
    per_entity: Dict[str, List[Event]] = {}
    for entity in entities:
        evs = []
        for event in events_all:
            ts = event.first_published_at
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts < cutoff:
                continue
            if entity_matches_event(db, entity, event):
                evs.append(event)
        evs.sort(key=lambda e: ((e.first_published_at or now), e.id), reverse=True)
        per_entity[entity.id] = evs

    columns = [{"id": e.id, "name": e.canonical_name, "type": e.type, "domain": e.domain, "qualifiers": e.qualifiers or {}} for e in entities]
    price_cells = {e.id: _price_cell(db, user, e, [ev for ev in per_entity[e.id] if ev.action == "price_change" or ev.change_type == "price_change"]) for e in entities}
    price_present = [c for c in price_cells.values() if not c["missing"]]
    comparable_keys = ("currency", "unit", "billingPeriod", "region", "taxInclusive")
    all_priced = len(price_present) == len(entities)
    contexts = {tuple(c.get(k) for k in comparable_keys) for c in price_cells.values()} if all_priced else set()
    same_context = bool(all_priced) and len(contexts) == 1
    price_row_comparable = bool(all_priced and same_context)
    for cell in price_cells.values():
        cell["comparable"] = bool(price_row_comparable and not cell["missing"])
        cell["cellComparable"] = cell["comparable"]
    price_note = None
    if not all_priced:
        price_note = "部分实体缺少同口径价格，整行不可比；缺失值不按 0 处理。"
    elif not same_context:
        price_note = "币种、单位、计费周期、区域或税务口径不一致，整行不可比，不自动换算。"

    rows = []
    # product
    product_cells = {}
    for entity in entities:
        products = [ev for ev in per_entity[entity.id] if ev.action == "official_release" or ev.change_type == "official_release"]
        if products:
            ev = products[0]
            product_cells[entity.id] = {
                "value": ev.headline, "display": ev.headline, "unit": "事件", "missing": False, "comparable": True,
                "evidenceIds": _event_evidence_ids(db, user, ev), "eventIds": [ev.id], "note": None,
            }
        else:
            product_cells[entity.id] = {"value": None, "display": "未发现发布", "unit": "事件", "missing": True, "comparable": False, "evidenceIds": [], "eventIds": [], "note": "当前时间窗内缺少发布事件。"}
    rows.append({"metric": "product", "label": "产品动态", "comparable": all(not c["missing"] for c in product_cells.values()), "cells": product_cells, "note": None})

    rows.append({"metric": "price", "label": "价格", "comparable": price_row_comparable, "cells": price_cells, "note": price_note})

    metric_specs = [
        ("research", "研究进展", lambda ev: ev.action == "major_research" or ev.change_type == "major_research"),
        ("partnership", "合作与集成", lambda ev: ev.action in ("partnership", "integration", "acquisition", "merger") or ev.change_type in ("partnership", "integration")),
        ("hiring", "招聘信号", lambda ev: ev.action == "hiring" or ev.change_type == "hiring"),
        ("comparison", "对比与评测", lambda ev: ev.action in ("comparison", "benchmark", "ranking") or ev.change_type in ("comparison", "ranking")),
    ]
    for metric, label, predicate in metric_specs:
        cells = {}
        for entity in entities:
            matched = [ev for ev in per_entity[entity.id] if predicate(ev)]
            cell = _count_cell(matched)
            evidence_ids = []
            for ev in matched[:10]:
                evidence_ids.extend(_event_evidence_ids(db, user, ev))
            cell["evidenceIds"] = list(dict.fromkeys(evidence_ids))
            cell["display"] = f"{len(matched)} 项"
            cells[entity.id] = cell
        rows.append({"metric": metric, "label": label, "comparable": True, "cells": cells, "note": None})

    for row in rows:
        for cell in row["cells"].values():
            cell["evidence"] = list(cell.get("evidenceIds") or [])
            cell.setdefault("missing", False)
            cell.setdefault("unit", None)

    return wrap({
        "windowDays": window,
        "asOf": iso(now),
        "columns": columns,
        "rows": rows,
        "metricOrder": [r["metric"] for r in rows],
        "note": "对比仅使用当前身份可读事件与同口径观测；缺失不补零，跨币种/周期不自动换算。",
    }, request)


# ---------------------------------------------------------------------------
# Topics
# ---------------------------------------------------------------------------


def _topic_access(db: DBSession, user, topic_id: str) -> Topic:
    topic = found_or_404(db.get(Topic, topic_id))
    if not can_read(db, user, scope_id=topic.scope_id, classification=topic.classification, owner_id=topic.owner_id, object_type="topic", object_id=topic.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return topic


def _topic_detail(db: DBSession, user, topic: Topic) -> dict:
    events = list(db.scalars(
        select(Event).where(
            readable_condition(Event, db, user), Event.status == "active", Event.merged_into_id.is_(None), Event.verification != "withdrawn"
        )
    ).all())
    links = {link.event_id: link for link in db.scalars(select(TopicEvent).where(TopicEvent.topic_id == topic.id)).all()}
    auto_events, manual_events, excluded_events = [], [], []
    for event in events:
        link = links.get(event.id)
        if link is not None and link.excluded:
            excluded_events.append((event, link))
            continue
        if link is not None and not link.excluded:
            manual_events.append(event)
            continue
        if auto_topic_match(topic, event):
            auto_events.append(event)
    sort_key = lambda e: (float(e.score or 0), (e.first_published_at.isoformat() if e.first_published_at else ""), e.id)
    auto_events.sort(key=sort_key, reverse=True)
    manual_events.sort(key=sort_key, reverse=True)
    excluded_events.sort(key=lambda pair: sort_key(pair[0]), reverse=True)

    def with_mode(event: Event, mode: str) -> dict:
        item = event_item(db, user, event)
        item["includeMode"] = mode
        item["excluded"] = False
        return item

    final = [(e, "manual") for e in manual_events] + [(e, "auto") for e in auto_events]
    final.sort(key=lambda pair: sort_key(pair[0]), reverse=True)
    data = topic_dict(topic)
    data.update({
        "events": [with_mode(e, mode) for e, mode in final],
        "autoMatched": [with_mode(e, "auto") for e in auto_events],
        "manual": [with_mode(e, "manual") for e in manual_events],
        "excluded": [
            {**event_item(db, user, e), "includeMode": "manual", "excluded": True, "excludeReason": link.reason, "topicEventId": link.id}
            for e, link in excluded_events
        ],
        "eventCount": len(final),
        "autoCount": len(auto_events),
        "manualCount": len(manual_events),
        "excludedCount": len(excluded_events),
        "manualExclusionWins": True,
    })
    return data


@router.get("/topics")
def list_topics(
    request: Request,
    scopeId: Optional[str] = None,
    includeArchived: bool = False,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    stmt = select(Topic).where(readable_condition(Topic, db, user))
    if scopeId:
        stmt = stmt.where(Topic.scope_id == scopeId)
    if not includeArchived:
        stmt = stmt.where(Topic.archived == False)  # noqa: E712
    rows = db.scalars(stmt.order_by(Topic.created_at.asc())).all()
    items = []
    for topic in rows:
        d = topic_dict(topic)
        d["eventCount"] = len([e for e in _topic_detail(db, user, topic)["events"]])
        items.append(d)
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/topics")
def create_topic(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "专题名称", 200)
    scope_id = pick(data, "scopeId", "scope_id") or "company"
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not ("admin" in (user.roles or []) or can_action(db, user, scope_id, "topic:edit")):
        raise ApiError(403, "FORBIDDEN", "需要分析员、审核人或团队负责人权限。")
    include = data.get("include") or {}
    exclude = data.get("exclude") or []
    if not isinstance(include, dict):
        raise validation_error("include", "include 必须是对象。", "type_error")
    if not isinstance(exclude, list):
        raise validation_error("exclude", "exclude 必须是数组。", "type_error")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in LEVELS:
        raise validation_error("classification", "classification 无效。", "invalid")

    def handler():
        topic = Topic(
            name=name,
            description=optional_text(data, "description") or "",
            question=optional_text(data, "question") or "",
            include=include,
            exclude=exclude,
            scope_id=scope_id,
            classification=classification,
            owner_id=user.id,
            pinned_conclusion=optional_text(data, "pinnedConclusion", "pinned_conclusion"),
            review_date=parse_dt(pick(data, "reviewDate", "review_date"), "reviewDate"),
            archived=parse_bool(data.get("archived"), False),
        )
        db.add(topic)
        db.flush()
        audit_event(db, request, user, "topic.create", "topic", topic.id, scope_id=scope_id, diff={"name": name})
        db.commit()
        return wrap(_topic_detail(db, user, topic), request), 201

    return idempotent(db, user, request, "topic.create", data, handler)


@router.get("/topics/{topic_id}")
def get_topic(topic_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    topic = _topic_access(db, user, topic_id)
    return wrap(_topic_detail(db, user, topic), request)


@router.patch("/topics/{topic_id}")
def update_topic(
    topic_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    topic = _topic_access(db, user, topic_id)
    if not (topic.owner_id == user.id or "admin" in (user.roles or []) or can_action(db, user, topic.scope_id, "topic:edit")):
        raise ApiError(403, "FORBIDDEN", "需要分析员、审核人或团队负责人权限。")
    if "include" in data and not isinstance(data["include"], dict):
        raise validation_error("include", "include 必须是对象。", "type_error")
    if "exclude" in data and not isinstance(data["exclude"], list):
        raise validation_error("exclude", "exclude 必须是数组。", "type_error")

    def handler():
        changed = []
        if "name" in data:
            topic.name = require_text(data, "name", "专题名称", 200)
            changed.append("name")
        if "description" in data:
            topic.description = optional_text(data, "description") or ""
            changed.append("description")
        if "question" in data:
            topic.question = optional_text(data, "question") or ""
            changed.append("question")
        if "include" in data:
            topic.include = data["include"]
            changed.append("include")
        if "exclude" in data:
            topic.exclude = data["exclude"]
            changed.append("exclude")
        if "pinnedConclusion" in data or "pinned_conclusion" in data:
            topic.pinned_conclusion = pick(data, "pinnedConclusion", "pinned_conclusion")
            changed.append("pinnedConclusion")
        if "reviewDate" in data or "review_date" in data:
            topic.review_date = parse_dt(pick(data, "reviewDate", "review_date"), "reviewDate")
            changed.append("reviewDate")
        if "archived" in data:
            topic.archived = parse_bool(data.get("archived"))
            changed.append("archived")
        if not changed:
            raise validation_error("body", "没有可更新的字段。", "empty")
        audit_event(db, request, user, "topic.update", "topic", topic.id, scope_id=topic.scope_id, diff={"fields": changed, "archived": topic.archived})
        db.commit()
        return wrap(_topic_detail(db, user, topic), request), 200

    return idempotent(db, user, request, f"topic.update:{topic.id}", data, handler)


@router.post("/topics/{topic_id}/events")
def set_topic_event(
    topic_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    topic = _topic_access(db, user, topic_id)
    if not (topic.owner_id == user.id or "admin" in (user.roles or []) or can_action(db, user, topic.scope_id, "topic:edit")):
        raise ApiError(403, "FORBIDDEN", "需要分析员、审核人或团队负责人权限。")
    event_id = pick(data, "eventId", "event_id")
    if not event_id:
        raise validation_error("eventId", "eventId 不能为空。", "required")
    event = readable_event_by_id(db, user, str(event_id))
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    excluded = parse_bool(data.get("excluded"), False)
    reason = optional_text(data, "reason")

    def handler():
        link = db.scalar(select(TopicEvent).where(TopicEvent.topic_id == topic.id, TopicEvent.event_id == event.id))
        if link is None:
            link = TopicEvent(topic_id=topic.id, event_id=event.id, mode="manual", excluded=excluded, reason=reason)
            db.add(link)
        else:
            link.mode = "manual"
            link.excluded = excluded
            link.reason = reason
        db.flush()
        audit_event(db, request, user, "topic.event.set", "topic_event", link.id, scope_id=topic.scope_id, diff={"topicId": topic.id, "eventId": event.id, "excluded": excluded})
        db.commit()
        detail = _topic_detail(db, user, topic)
        detail["updatedEvent"] = {"eventId": event.id, "excluded": excluded, "mode": "manual"}
        return wrap(detail, request), 200

    return idempotent(db, user, request, f"topic.event:{topic.id}:{event.id}", data, handler)


# ---------------------------------------------------------------------------
# Monitors
# ---------------------------------------------------------------------------


def _visible_monitor(db: DBSession, user, monitor_id: str) -> Monitor:
    monitor = found_or_404(db.get(Monitor, monitor_id))
    if not can_read(db, user, scope_id=monitor.scope_id, classification=monitor.classification, owner_id=monitor.owner_id, object_type="monitor", object_id=monitor.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return monitor


def _can_manage_monitor(db: DBSession, user, monitor: Monitor) -> bool:
    return ("admin" in (user.roles or [])) or monitor.owner_id == user.id or can_action(db, user, monitor.scope_id, "monitor:manage")


@router.get("/monitors")
def list_monitors(
    request: Request,
    scopeId: Optional[str] = None,
    entityId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    stmt = select(Monitor).where(readable_condition(Monitor, db, user))
    if scopeId:
        stmt = stmt.where(Monitor.scope_id == scopeId)
    if entityId:
        stmt = stmt.where(Monitor.entity_id == entityId)
    rows = db.scalars(stmt.order_by(Monitor.updated_at.desc())).all()
    return wrap({"items": [monitor_dict(db, m) for m in rows], "total": len(rows)}, request)


@router.post("/monitors")
def create_monitor(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "监控名称", 200)
    scope_id = pick(data, "scopeId", "scope_id") or "company"
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not ("admin" in (user.roles or []) or can_action(db, user, scope_id, "monitor:manage")):
        raise ApiError(403, "FORBIDDEN", "需要分析员或团队负责人权限。")
    entity = None
    entity_id = pick(data, "entityId", "entity_id")
    if entity_id:
        entity = _visible_entity(db, user, str(entity_id))
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in LEVELS:
        raise validation_error("classification", "classification 无效。", "invalid")

    def handler():
        monitor = Monitor(
            entity_id=entity.id if entity else None,
            name=name,
            product_name=optional_text(data, "productName", "product_name", max_len=200),
            scope_id=scope_id,
            classification=classification,
            owner_id=user.id,
            regions=list(data.get("regions") or []),
            currencies=list(data.get("currencies") or []),
            dimensions=list(data.get("dimensions") or []),
            sources=list(data.get("sources") or []),
            frequency=str(data.get("frequency") or "daily"),
            state="active",
        )
        db.add(monitor)
        db.flush()
        audit_event(db, request, user, "monitor.create", "monitor", monitor.id, scope_id=scope_id, diff={"entityId": monitor.entity_id, "frequency": monitor.frequency})
        db.commit()
        return wrap(monitor_dict(db, monitor), request), 201

    return idempotent(db, user, request, "monitor.create", data, handler)


@router.patch("/monitors/{monitor_id}")
def update_monitor(
    monitor_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    monitor = _visible_monitor(db, user, monitor_id)
    if not _can_manage_monitor(db, user, monitor):
        raise ApiError(403, "FORBIDDEN", "需要该监控范围的管理权限。")
    if "entityId" in data or "entity_id" in data:
        eid = pick(data, "entityId", "entity_id")
        if eid:
            monitor.entity_id = _visible_entity(db, user, str(eid)).id
        else:
            monitor.entity_id = None
    if "name" in data:
        monitor.name = require_text(data, "name", "监控名称", 200)
    if "productName" in data or "product_name" in data:
        monitor.product_name = optional_text(data, "productName", "product_name", max_len=200)
    for key in ("regions", "currencies", "dimensions", "sources"):
        if key in data:
            if not isinstance(data[key], list):
                raise validation_error(key, f"{key} 必须是数组。", "type_error")
            setattr(monitor, key, data[key])
    if "frequency" in data:
        monitor.frequency = require_text(data, "frequency", "频率", 32)
    if "state" in data or "status" in data:
        state = pick(data, "state", "status")
        if state not in ("active", "paused"):
            raise validation_error("state", "state 必须是 active 或 paused。", "invalid")
        monitor.state = state
    audit_event(db, request, user, "monitor.update", "monitor", monitor.id, scope_id=monitor.scope_id, diff={"fields": sorted(data.keys()), "state": monitor.state})
    db.commit()
    return wrap(monitor_dict(db, monitor), request)


@router.get("/monitors/{monitor_id}/diffs")
def monitor_diffs(monitor_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    monitor = _visible_monitor(db, user, monitor_id)
    rows = db.scalars(select(MonitorDiff).where(MonitorDiff.monitor_id == monitor.id).order_by(MonitorDiff.created_at.desc()).limit(100)).all()
    readable = []
    for row in rows:
        if row.evidence_id:
            ev = db.get(Evidence, row.evidence_id)
            if ev is None or not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
                # Diffs without readable supporting evidence are still returned only without the evidence reference.
                d = diff_dict(row)
                d["evidenceId"] = None
                readable.append(d)
                continue
        readable.append(diff_dict(row))
    return wrap({"monitorId": monitor.id, "items": readable, "total": len(rows)}, request)


def _numeric(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except Exception:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


@router.post("/monitors/{monitor_id}/observations")
def add_observation(
    monitor_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    monitor = _visible_monitor(db, user, monitor_id)
    if not _can_manage_monitor(db, user, monitor):
        raise ApiError(403, "FORBIDDEN", "需要该监控范围的管理权限。")
    field = require_text(data, "field", "观测字段", 80)
    raw_value = data.get("value")
    if raw_value is None or (isinstance(raw_value, str) and not raw_value.strip()):
        raise ApiError(
            422, "VALUE_MISSING", "观测值缺失，不生成差异，也不会按 0 记录。",
            [{"field": "value", "message": "缺少观测值；缺失不会按 0 处理。", "code": "required"}],
        )
    value_text = str(raw_value).strip()
    numeric = _numeric(raw_value)
    observed_at = parse_dt(pick(data, "observedAt", "observed_at"), "observedAt") or utcnow()
    effective_at = parse_dt(pick(data, "effectiveAt", "effective_at"), "effectiveAt") or observed_at
    change_type = str(data.get("changeType") or data.get("change_type") or ("price" if field.lower() in ("price", "单价", "价格") else field))
    unit = optional_text(data, "unit", max_len=64)
    currency = optional_text(data, "currency", max_len=8)
    region = optional_text(data, "region", max_len=64)
    billing = optional_text(data, "billingPeriod", "billing_period", max_len=32)
    tax = data.get("taxInclusive") if "taxInclusive" in data else data.get("tax_inclusive")
    tax_inclusive = parse_bool(tax) if tax is not None else None
    evidence_id = pick(data, "evidenceId", "evidence_id")
    if evidence_id:
        ev = db.get(Evidence, str(evidence_id))
        if ev is None or not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    def handler():
        previous = db.scalar(
            select(Observation).where(Observation.monitor_id == monitor.id, Observation.field == field).order_by(Observation.observed_at.desc(), Observation.created_at.desc()).limit(1)
        )
        obs = Observation(
            monitor_id=monitor.id,
            field=field,
            value=value_text,
            numeric_value=numeric,
            unit=unit,
            currency=currency,
            region=region,
            billing_period=billing,
            tax_inclusive=tax_inclusive,
            observed_at=observed_at,
            source_revision_id=str(evidence_id) if evidence_id else None,
        )
        db.add(obs)
        db.flush()
        monitor.last_checked_at = utcnow()
        diff = None
        comparable = False
        changed = False
        note = None
        if previous is not None:
            keys = ("unit", "currency", "region", "billing_period", "tax_inclusive")
            differing = [k for k in keys if getattr(previous, k) != getattr(obs, k)]
            same_value = previous.value == obs.value and not differing
            if not same_value:
                changed = True
                comparable = not differing
                old_num = previous.numeric_value
                new_num = obs.numeric_value
                percent_text = ""
                if comparable and field.lower() in ("price", "单价", "价格"):
                    if old_num is not None and new_num is not None and old_num != 0:
                        pct = (new_num - old_num) / old_num * 100.0
                        percent_text = f"；同口径单价变化 {pct:+.2f}%（不代表总成本变化）"
                    elif old_num is not None and new_num is not None and old_num == 0:
                        comparable = False
                        note = "原值为 0，无法计算价格变化百分比；不推断总成本变化。"
                    else:
                        comparable = False
                        note = "价格不是数值，不能计算变化百分比；不推断总成本变化。"
                if differing:
                    note = "计价口径不一致（" + "、".join(differing) + "），不计算百分比、不自动换算。"
                scope_desc = " / ".join(
                    str(x) for x in (
                        region or "地区未注明",
                        f"{currency or ''}{unit or ''}".strip() or "单位未注明",
                        billing or "周期未注明",
                        "含税" if tax_inclusive is True else ("未税" if tax_inclusive is False else "税务口径未定"),
                    )
                )
                if comparable and field.lower() not in ("price", "单价", "价格") and old_num is None and new_num is None:
                    note = "文本观测已变化，未计算百分比。"
                diff = MonitorDiff(
                    monitor_id=monitor.id,
                    change_type=change_type,
                    old_value=previous.value,
                    new_value=obs.value,
                    old_numeric=old_num,
                    new_numeric=new_num,
                    unit=unit or previous.unit,
                    currency=currency or previous.currency,
                    scope_desc=scope_desc,
                    effective_at=effective_at,
                    status="pending",
                    comparable=comparable,
                    note=(note + percent_text) if note else (percent_text.lstrip("；") or (f"同口径{field}变化" if comparable else "不同口径，不可比")),
                    evidence_id=str(evidence_id) if evidence_id else None,
                )
                db.add(diff)
                db.flush()
            else:
                comparable = True
                note = "观测值与口径均未变化，不生成差异。"
        audit_event(
            db, request, user, "monitor.observe", "monitor", monitor.id, scope_id=monitor.scope_id,
            diff={"field": field, "comparable": bool(diff.comparable) if diff else comparable, "changed": changed, "hasDiff": diff is not None},
        )
        db.commit()
        out = {
            "observation": observation_dict(obs),
            "diff": diff_dict(diff) if diff else None,
            "changed": changed,
            "comparable": diff.comparable if diff else comparable,
            "note": note,
        }
        return wrap(out, request), 201

    return idempotent(db, user, request, f"monitor.observe:{monitor.id}", data, handler)


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------


def _trend_event_data(db: DBSession, user, events: List[Event]) -> List[dict]:
    topics = readable_topics(db, user, include_archived=False)
    docs = []
    for event in events:
        if event.status != "active" or event.merged_into_id or event.verification == "withdrawn":
            continue
        themes = []
        for topic in topics:
            link = db.scalar(select(TopicEvent).where(TopicEvent.topic_id == topic.id, TopicEvent.event_id == event.id))
            if link is not None:
                if not link.excluded:
                    themes.append(topic.name)
            elif auto_topic_match(topic, event):
                themes.append(topic.name)
        docs.append({
            "id": event.id,
            "first_published_at": event.first_published_at,
            "origin_family": event_origin_family(db, event),
            "themes": themes or ["未分类"],
            "withdrawn": False,
        })
    return docs


@router.get("/trends")
def calculate_trend(
    request: Request,
    scopeId: Optional[str] = None,
    window: int = 7,
    days: Optional[int] = None,
    timezone: Optional[str] = None,
    coverage: Optional[float] = None,
    asOf: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    if days is not None:
        window_days = parse_int(days, "days", default=7, minimum=1, maximum=365) or 7
    else:
        if window not in (7, 30, 90):
            raise validation_error("window", "window 必须是 7、30 或 90。", "invalid")
        window_days = window
    pref = get_preference(db, user)
    tz_name = (timezone or pref.timezone or get_settings().timezone or "Asia/Shanghai").strip()
    try:
        ZoneInfo(tz_name)
    except Exception:
        raise validation_error("timezone", "时区无效，请使用 IANA 时区名。", "invalid")
    if coverage is None:
        coverage_val = 1.0
    else:
        try:
            coverage_val = float(coverage)
        except Exception:
            raise validation_error("coverage", "coverage 必须是 0–1 的数字。", "format")
        if coverage_val > 1.0:
            coverage_val = coverage_val / 100.0
        if coverage_val < 0:
            raise validation_error("coverage", "coverage 不能小于 0。", "invalid")
        coverage_val = min(1.0, coverage_val)
    now = parse_dt(asOf, "asOf") if asOf else utcnow()
    if now is None:
        now = utcnow()

    if scopeId:
        scope = db.get(Scope, scopeId)
        if scope is None or scope.id not in visible_scope_ids(db, user):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        stmt = select(Event).where(readable_condition(Event, db, user), Event.scope_id == scopeId)
        snapshot_scope_id = scopeId
    else:
        from ..common import personal_scope

        personal = personal_scope(db, user)
        stmt = select(Event).where(readable_condition(Event, db, user))
        snapshot_scope_id = personal.id
    events = list(db.scalars(stmt).all())
    docs = _trend_event_data(db, user, events)
    result = scoring.compute_trend(docs, window_days=window_days, tz=tz_name, as_of=now, coverage=coverage_val)
    snapshot = TrendSnapshot(
        scope_id=snapshot_scope_id,
        classification="restricted" if any(e.classification == "restricted" for e in events) else "internal",
        window_days=window_days,
        as_of=now,
        timezone=tz_name,
        params={"scopeId": scopeId, "coverage": coverage_val, "policyVersion": user.policy_version, "eventCount": len(docs)},
        result=result,
        policy_version=f"v1:u{user.policy_version}",
        coverage=coverage_val,
        created_by=user.id,
    )
    db.add(snapshot)
    db.flush()
    audit_event(db, request, user, "trend.calculate", "trend_snapshot", snapshot.id, scope_id=snapshot_scope_id, diff={"windowDays": window_days, "coverage": coverage_val, "timezone": tz_name})
    db.commit()
    data = {"id": snapshot.id, "snapshotId": snapshot.id, "scopeId": snapshot.scope_id, "windowDays": window_days, "timezone": tz_name, "coverage": coverage_val, "coverageOk": coverage_val >= 0.8}
    data.update(result)
    data["result"] = result
    data["policyVersion"] = snapshot.policy_version
    data["degraded"] = {"vector": True, "note": "本地全文与授权过滤可用；向量检索未配置。"}
    return wrap(data, request)


@router.get("/trends/{snapshot_id}/events")
def trend_events(snapshot_id: str, request: Request, theme: Optional[str] = None, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    snapshot = found_or_404(db.get(TrendSnapshot, snapshot_id))
    if not can_read(db, user, scope_id=snapshot.scope_id, classification=snapshot.classification, object_type="trend_snapshot", object_id=snapshot.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    result = snapshot.result or {}
    topics = result.get("topics") or []
    selected_topic = None
    if theme:
        for topic in topics:
            if topic.get("theme") == theme:
                selected_topic = topic
                break
        if selected_topic is None:
            raise ApiError(404, "NOT_FOUND", "主题无可用事件。")
        candidate_ids = list(selected_topic.get("eventIds") or [])
    else:
        candidate_ids = []
        for topic in topics:
            for eid in topic.get("eventIds") or []:
                if eid not in candidate_ids:
                    candidate_ids.append(eid)
    accessible = []
    seen = set()
    for eid in candidate_ids:
        if eid in seen:
            continue
        seen.add(eid)
        event = readable_event_by_id(db, user, eid)
        if event is None or event.verification == "withdrawn" or event.merged_into_id:
            continue
        accessible.append(event)
    accessible.sort(key=lambda e: (float(e.score or 0), (e.first_published_at.isoformat() if e.first_published_at else ""), e.id), reverse=True)
    items = [event_item(db, user, e) for e in accessible]
    selected_summary = None
    if selected_topic is not None:
        selected_summary = {k: selected_topic.get(k) for k in ("theme", "current", "previous", "today", "independentOrigins", "change", "coverage", "acceleration")}
    recalculation = {
        "snapshotId": snapshot.id,
        "windowDays": snapshot.window_days,
        "timezone": snapshot.timezone,
        "asOf": iso(snapshot.as_of),
        "coverage": snapshot.coverage,
        "coverageOk": snapshot.coverage >= 0.8,
        "policyVersion": snapshot.policy_version,
        "currentStart": result.get("currentStart"),
        "currentEnd": result.get("currentEnd"),
        "previousStart": result.get("previousStart"),
        "scoringVersion": result.get("scoringVersion"),
        "formula": "当前期与上期按首个可验证公告日归入完整自然日；变化率=(A-B)/B，B<5 样本不足，B=0 且 A>0 为新增，覆盖率<80% 不展示增幅排名。",
        "note": "事件按当前身份重新鉴权，已被撤权或撤回的事件不会返回；总数与列表均仅统计当前可读事件。",
    }
    return wrap({
        "snapshotId": snapshot.id,
        "theme": theme,
        "themeSummary": selected_summary,
        "items": items,
        "total": len(items),
        "asOf": iso(snapshot.as_of),
        "windowDays": snapshot.window_days,
        "timezone": snapshot.timezone,
        "coverage": snapshot.coverage,
        "recalculation": recalculation,
        "explanation": recalculation["formula"],
    }, request)
