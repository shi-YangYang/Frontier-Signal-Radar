from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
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
    optional_text,
    parse_bool,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..db import get_db, utcnow
from ..domain import readable_event_by_id, resolve_event
from ..models import (
    Collection,
    CollectionItem,
    Entity,
    Event,
    InboxItem,
    Post,
    Preference,
    Reading,
    SavedView,
    Scope,
    Source,
    Topic,
    User,
    Watch,
)
from ..policy import can_read, readable_condition
from ..security import ApiError, get_current_user
from ..serializers import (
    event_item,
    get_preference,
    post_dict,
    preference_dict,
    user_dict,
)
from ..services.search import QueryError, search_workspace

router = APIRouter()
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WATCH_TYPES = {"event", "topic", "entity", "source", "keyword"}
WATCH_MODES = {"feed", "notify", "both"}


def _watch_dict(watch: Watch, target: Optional[dict] = None) -> dict:
    return {
        "id": watch.id,
        "targetType": watch.target_type,
        "targetId": watch.target_id,
        "mode": watch.mode,
        "label": watch.label,
        "target": target,
        "targetAvailable": True,
        "createdAt": iso(watch.created_at),
    }


def _available_watches(db: DBSession, user) -> List[dict]:
    output = []
    for watch in db.scalars(select(Watch).where(Watch.user_id == user.id).order_by(Watch.created_at.desc())).all():
        target = None
        available = True
        if watch.target_type == "event":
            ev = readable_event_by_id(db, user, watch.target_id)
            if ev is None:
                available = False
            else:
                target = {"id": ev.id, "type": "event", "title": ev.headline}
        elif watch.target_type == "entity":
            ent = db.get(Entity, watch.target_id)
            if ent is None or not can_read(db, user, scope_id=ent.scope_id, classification=ent.classification, object_type="entity", object_id=ent.id):
                available = False
            else:
                target = {"id": ent.id, "type": ent.type, "title": ent.canonical_name}
        elif watch.target_type == "topic":
            topic = db.get(Topic, watch.target_id)
            if topic is None or not can_read(db, user, scope_id=topic.scope_id, classification=topic.classification, object_type="topic", object_id=topic.id):
                available = False
            else:
                target = {"id": topic.id, "type": "topic", "title": topic.name}
        elif watch.target_type == "source":
            src = db.get(Source, watch.target_id)
            if src is None or not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
                available = False
            else:
                target = {"id": src.id, "type": "source", "title": src.name}
        elif watch.target_type == "keyword":
            target = {"id": watch.target_id, "type": "keyword", "title": watch.label or watch.target_id}
        if available:
            output.append(_watch_dict(watch, target))
    return output


def _collection_item_payload(db: DBSession, user, item: CollectionItem) -> Optional[dict]:
    event = readable_event_by_id(db, user, item.event_id)
    if event is None:
        return None
    return {
        "id": item.id,
        "collectionId": item.collection_id,
        "eventId": event.id,
        "originalEventId": item.event_id,
        "note": item.note,
        "folder": item.folder,
        "createdAt": iso(item.created_at),
        "event": event_item(db, user, event),
    }


def _collection_payload(db: DBSession, user, collection: Collection, *, include_items: bool = True) -> dict:
    items_raw = db.scalars(
        select(CollectionItem).where(CollectionItem.collection_id == collection.id, CollectionItem.user_id == user.id).order_by(CollectionItem.created_at.desc())
    ).all()
    items = []
    seen_events = set()
    for raw in items_raw:
        payload = _collection_item_payload(db, user, raw)
        if payload is None or payload["eventId"] in seen_events:
            continue
        seen_events.add(payload["eventId"])
        if include_items:
            items.append(payload)
    return {
        "id": collection.id,
        "name": collection.name,
        "description": collection.description,
        "itemCount": len(items),
        "items": items if include_items else [],
        "createdAt": iso(collection.created_at),
        "updatedAt": iso(collection.updated_at),
    }


def _views_for(db: DBSession, user) -> List[dict]:
    rows = db.scalars(select(SavedView).where(SavedView.user_id == user.id).order_by(SavedView.updated_at.desc())).all()
    return [
        {"id": v.id, "name": v.name, "kind": v.kind, "query": v.query or {}, "snapshot": v.snapshot or {}, "createdAt": iso(v.created_at), "updatedAt": iso(v.updated_at)}
        for v in rows
    ]


def _history_for(db: DBSession, user, limit: int = 30) -> dict:
    rows = db.scalars(select(Reading).where(Reading.user_id == user.id).order_by(Reading.read_at.desc())).all()
    items = []
    seen = set()
    for reading in rows:
        event = readable_event_by_id(db, user, reading.event_id)
        if event is None or event.id in seen:
            continue
        seen.add(event.id)
        items.append({
            "eventId": event.id,
            "readRev": reading.read_rev,
            "readAt": iso(reading.read_at),
            "hasUpdate": reading.read_rev < event.current_rev,
            "event": event_item(db, user, event),
        })
        if len(items) >= limit:
            break
    return {"items": items, "total": len(seen)}


def _unread_inbox_count(db: DBSession, user) -> int:
    rows = db.scalars(select(InboxItem).where(InboxItem.user_id == user.id, InboxItem.read_at.is_(None))).all()
    count = 0
    for item in rows:
        if item.event_id:
            if readable_event_by_id(db, user, item.event_id) is not None:
                count += 1
        else:
            count += 1
    return count


@router.post("/search")
def search_endpoint(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    q = pick(data, "q", "query")
    if not isinstance(q, str) or not q.strip():
        raise ApiError(422, "QUERY_INVALID", "请输入查询语句。", [{"field": "q", "message": "查询不能为空。", "position": 0}])
    filters = data.get("filters") or {}
    if not isinstance(filters, dict):
        raise validation_error("filters", "filters 必须是对象。", "type_error")
    sort = str(data.get("sort") or "relevance")
    if sort not in ("relevance", "latest", "importance"):
        raise validation_error("sort", "sort 必须是 relevance、latest 或 importance。", "invalid")
    limit = limit_param(data.get("limit"), default=30)
    offset = 0
    cursor_data = decode_cursor(data.get("cursor"))
    if cursor_data is not None:
        if cursor_data.get("v") != 1 or cursor_data.get("pv") != user.policy_version:
            raise ApiError(410, "CURSOR_EXPIRED", "搜索游标已失效，请重新搜索。")
        offset = int(cursor_data.get("offset") or 0)
    try:
        result = search_workspace(db, user, q, filters=filters, sort=sort, limit=limit, offset=offset)
    except QueryError as exc:
        raise ApiError(422, "QUERY_INVALID", exc.message, [{"field": "q", "message": exc.message, "position": exc.position}])
    # Enrich event/post items with full permission-aware display fields.
    for entry in result["groups"]["events"]["items"]:
        event = readable_event_by_id(db, user, entry["id"])
        if event is None:
            continue
        enriched = event_item(db, user, event)
        enriched["relevance"] = entry.get("relevance", 0)
        enriched["snippet"] = entry.get("summary") or enriched.get("summary")
        entry.update({
            "headline": enriched["headline"], "title": enriched["title"], "summary": enriched["summary"],
            "score": enriched["score"], "scopeId": enriched["scopeId"], "classification": enriched["classification"],
            "firstPublishedAt": enriched["firstPublishedAt"], "subject": enriched["subject"], "unread": enriched["unread"],
        })
    for entry in result["groups"]["posts"]["items"]:
        post = db.get(Post, entry["id"])
        if post is not None:
            p = post_dict(db, post)
            p["relevance"] = entry.get("relevance", 0)
            entry.update(p)
    has_more = any(group.get("total", 0) > offset + limit for group in result["groups"].values() if isinstance(group, dict))
    next_cursor = encode_cursor({"v": 1, "pv": user.policy_version, "offset": offset + limit}) if has_more else None
    result["nextCursor"] = next_cursor
    return wrap(result, request, next_cursor)


@router.get("/views")
def list_views(request: Request, kind: Optional[str] = None, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    items = _views_for(db, user)
    if kind:
        items = [v for v in items if v["kind"] == kind]
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/views")
def create_view(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "视图名称", 160)
    kind = str(data.get("kind") or "search")
    if kind not in ("search", "events", "trends", "tasks", "reports"):
        raise validation_error("kind", "不支持的视图类型。", "invalid")
    query = data.get("query")
    if query is None and "q" in data:
        query = {"q": data.get("q"), "filters": data.get("filters") or {}, "sort": data.get("sort") or "relevance"}
    if not isinstance(query, dict):
        raise validation_error("query", "query 必须是对象。", "type_error")
    snapshot = data.get("snapshot") or {}
    if not isinstance(snapshot, dict):
        raise validation_error("snapshot", "snapshot 必须是对象。", "type_error")

    def handler():
        view = SavedView(user_id=user.id, name=name, kind=kind, query=query, snapshot=snapshot)
        db.add(view)
        db.flush()
        audit_event(db, request, user, "view.create", "saved_view", view.id, diff={"kind": kind})
        db.commit()
        return wrap({"id": view.id, "name": view.name, "kind": view.kind, "query": view.query, "snapshot": view.snapshot, "createdAt": iso(view.created_at), "updatedAt": iso(view.updated_at)}, request), 201

    return idempotent(db, user, request, "view.create", data, handler)


@router.delete("/views/{view_id}")
def delete_view(view_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    view = db.get(SavedView, view_id)
    if view is None or view.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    db.delete(view)
    db.commit()
    return wrap({"id": view_id, "deleted": True}, request)


@router.get("/collections")
def list_collections(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(Collection).where(Collection.user_id == user.id).order_by(Collection.created_at.asc())).all()
    items = [_collection_payload(db, user, c) for c in rows]
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/collections")
def create_collection(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "收藏夹名称", 120)
    if db.scalar(select(Collection).where(Collection.user_id == user.id, Collection.name == name)) is not None:
        raise ApiError(409, "COLLECTION_EXISTS", "已存在同名收藏夹。")

    def handler():
        col = Collection(user_id=user.id, name=name, description=optional_text(data, "description"))
        db.add(col)
        db.flush()
        audit_event(db, request, user, "collection.create", "collection", col.id, diff={"name": name})
        db.commit()
        return wrap(_collection_payload(db, user, col), request), 201

    return idempotent(db, user, request, "collection.create", data, handler)


def _own_collection(db: DBSession, user, collection_id: str) -> Collection:
    collection = db.get(Collection, collection_id)
    if collection is None or collection.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return collection


def _upsert_collection_item(collection_id: str, event_id: str, payload: dict, request: Request, user, db: DBSession):
    data = body_dict(payload)
    collection = _own_collection(db, user, collection_id)
    event = readable_event_by_id(db, user, event_id)
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    def handler():
        item = db.scalar(
            select(CollectionItem).where(
                CollectionItem.user_id == user.id,
                CollectionItem.collection_id == collection.id,
                CollectionItem.event_id == event.id,
            )
        )
        if item is None:
            item = CollectionItem(user_id=user.id, collection_id=collection.id, event_id=event.id, note=optional_text(data, "note"))
            db.add(item)
        elif "note" in data:
            item.note = optional_text(data, "note")
        if "folder" in data:
            item.folder = optional_text(data, "folder")
        db.flush()
        audit_event(db, request, user, "collection.item.put", "collection_item", item.id, diff={"collectionId": collection.id, "eventId": event.id})
        db.commit()
        return wrap(_collection_item_payload(db, user, item), request), 200

    return idempotent(db, user, request, f"collection.item.put:{collection_id}:{event.id}", data, handler)


@router.post("/collections/{collection_id}/items")
def add_collection_item_alias(
    collection_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    event_id = pick(data, "eventId", "event_id")
    if not event_id:
        raise validation_error("eventId", "eventId 不能为空。", "required")
    return _upsert_collection_item(collection_id, str(event_id), {"note": data.get("note"), "folder": data.get("folder")}, request, user, db)


@router.put("/collections/{collection_id}/items/{event_id}")
def put_collection_item(
    collection_id: str,
    event_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    return _upsert_collection_item(collection_id, event_id, payload, request, user, db)


@router.delete("/collections/{collection_id}/items/{event_id}")
def delete_collection_item(collection_id: str, event_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    collection = _own_collection(db, user, collection_id)
    target = resolve_event(db, event_id)
    target_id = target.id if target is not None else event_id
    items = db.scalars(
        select(CollectionItem).where(
            CollectionItem.collection_id == collection.id,
            CollectionItem.user_id == user.id,
            CollectionItem.event_id.in_([event_id, target_id]),
        )
    ).all()
    deleted = False
    for item in items:
        db.delete(item)
        deleted = True
    if deleted:
        audit_event(db, request, user, "collection.item.delete", "collection_item", f"{collection.id}:{target_id}", diff={"collectionId": collection.id, "eventId": target_id})
        db.commit()
    return wrap({"collectionId": collection.id, "eventId": target_id, "deleted": deleted}, request)


@router.put("/me/reading/{event_id}")
def mark_reading(
    event_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    event = readable_event_by_id(db, user, event_id)
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    read_rev = parse_int(pick(data, "readRev", "read_rev", "rev"), "readRev", default=event.current_rev, minimum=1)
    if read_rev is None:
        read_rev = event.current_rev
    read_rev = min(read_rev, event.current_rev)
    reading = db.scalar(select(Reading).where(Reading.user_id == user.id, Reading.event_id == event.id))
    now = utcnow()
    if reading is None:
        reading = Reading(user_id=user.id, event_id=event.id, read_rev=read_rev, read_at=now)
        db.add(reading)
    else:
        reading.read_rev = max(reading.read_rev or 0, read_rev)
        reading.read_at = now
    db.commit()
    return wrap({
        "eventId": event.id,
        "readRev": reading.read_rev,
        "readAt": iso(reading.read_at),
        "currentRev": event.current_rev,
        "unread": reading.read_rev < event.current_rev,
        "hasUpdate": reading.read_rev < event.current_rev,
    }, request)


@router.get("/me/history")
def my_history(request: Request, limit: int = 30, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    limit_value = limit_param(limit, default=30)
    return wrap(_history_for(db, user, limit=limit_value), request)


@router.delete("/me/history")
def clear_my_history(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(Reading).where(Reading.user_id == user.id)).all()
    deleted = len(rows)
    for row in rows:
        db.delete(row)
    audit_event(
        db, request, user, "me.history.delete", "reading", user.id,
        diff={"deleted": deleted},
    )
    db.commit()
    return wrap({"deleted": deleted}, request)


@router.get("/me/preferences")
def get_my_preferences(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    pref = get_preference(db, user)
    db.commit()
    return wrap(preference_dict(pref), request)


def _apply_preferences(pref: Preference, data: dict) -> None:
    if "timezone" in data:
        tz = str(data["timezone"] or "").strip()
        try:
            ZoneInfo(tz)
        except Exception:
            raise validation_error("timezone", "时区无效，请使用 IANA 时区名。", "invalid")
        pref.timezone = tz
    if "language" in data:
        lang = str(data["language"] or "").strip()
        if not lang:
            raise validation_error("language", "语言不能为空。", "required")
        pref.language = lang[:16]
    if "theme" in data:
        if data["theme"] not in ("light", "dark", "system"):
            raise validation_error("theme", "theme 必须是 light、dark 或 system。", "invalid")
        pref.theme = data["theme"]
    if "density" in data:
        if data["density"] not in ("compact", "comfortable"):
            raise validation_error("density", "density 必须是 compact 或 comfortable。", "invalid")
        pref.density = data["density"]
    quiet = data.get("quiet") if isinstance(data.get("quiet"), dict) else None
    qs = pick(data, "quietStart", "quiet_start", default=quiet.get("from") if quiet else None)
    qe = pick(data, "quietEnd", "quiet_end", default=quiet.get("to") if quiet else None)
    if "quietStart" in data or "quiet_start" in data or quiet is not None or "quietEnd" in data or "quiet_end" in data:
        for value, field in ((qs, "quietStart"), (qe, "quietEnd")):
            if value is not None and not HHMM_RE.match(str(value)):
                raise validation_error(field, "时间格式必须是 HH:MM。", "format")
        pref.quiet_start = str(qs) if qs is not None else None
        pref.quiet_end = str(qe) if qe is not None else None
    if "reducedTopics" in data or "reduced_topics" in data:
        topics = pick(data, "reducedTopics", "reduced_topics", default=[])
        if not isinstance(topics, list) or any(not isinstance(t, str) for t in topics):
            raise validation_error("reducedTopics", "reducedTopics 必须是字符串数组。", "type_error")
        pref.reduced_topics = topics[:100]
    if "onboardingDone" in data or "onboarding_done" in data:
        pref.onboarding_done = parse_bool(pick(data, "onboardingDone", "onboarding_done"))
    if "digestMode" in data or "digest_mode" in data:
        mode = pick(data, "digestMode", "digest_mode")
        if mode not in ("balanced", "immediate", "digest", "daily"):
            raise validation_error("digestMode", "digestMode 无效。", "invalid")
        pref.digest_mode = mode


@router.patch("/me/preferences")
def patch_my_preferences(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    pref = get_preference(db, user)
    _apply_preferences(pref, data)
    audit_event(db, request, user, "preferences.update", "preference", pref.id, diff={"fields": sorted(data.keys())})
    db.commit()
    return wrap(preference_dict(pref), request)


@router.post("/preferences/onboarding")
def onboarding(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    pref = get_preference(db, user)
    topics = data.get("topics") or []
    sources = data.get("sources") or []
    if not isinstance(topics, list) or not isinstance(sources, list):
        raise validation_error("topics", "topics 和 sources 必须是数组。", "type_error")
    if data.get("language"):
        pref.language = str(data["language"])[:16]
    notify = data.get("notify")
    if isinstance(notify, dict):
        notify = notify.get("enabled", False)
    pref.digest_mode = "immediate" if bool(notify) else "digest"
    pref.onboarding_done = True

    def handler():
        saved_topics = 0
        saved_sources = 0
        for item in topics:
            topic = None
            if isinstance(item, str):
                topic = db.get(Topic, item) or db.scalar(select(Topic).where(Topic.name == item))
            elif isinstance(item, dict) and item.get("id"):
                topic = db.get(Topic, str(item["id"]))
            if topic is None or not can_read(db, user, scope_id=topic.scope_id, classification=topic.classification, object_type="topic", object_id=topic.id):
                continue
            existing = db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.target_type == "topic", Watch.target_id == topic.id))
            if existing is None:
                db.add(Watch(user_id=user.id, target_type="topic", target_id=topic.id, mode="feed", label=topic.name))
            saved_topics += 1
        for item in sources:
            sid = item.get("id") if isinstance(item, dict) else item
            src = db.get(Source, str(sid)) if sid else None
            if src is None or not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
                continue
            existing = db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.target_type == "source", Watch.target_id == src.id))
            if existing is None:
                db.add(Watch(user_id=user.id, target_type="source", target_id=src.id, mode="feed", label=src.name))
            saved_sources += 1
        audit_event(db, request, user, "preferences.onboarding", "preference", pref.id, diff={"topics": saved_topics, "sources": saved_sources, "notify": bool(notify)})
        db.commit()
        out = preference_dict(pref)
        out.update({"savedTopics": saved_topics, "savedSources": saved_sources, "externalDelivery": False})
        return wrap(out, request), 200

    return idempotent(db, user, request, "preferences.onboarding", data, handler)


@router.get("/watches")
def list_watches(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    items = _available_watches(db, user)
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/watches")
def create_watch(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    target_type = str(pick(data, "targetType", "target_type") or "")
    target_id = str(pick(data, "targetId", "target_id") or "").strip()
    mode = str(data.get("mode") or "feed")
    if target_type not in WATCH_TYPES:
        raise validation_error("targetType", "targetType 无效。", "invalid")
    if mode not in WATCH_MODES:
        raise validation_error("mode", "mode 必须是 feed、notify 或 both。", "invalid")
    if not target_id or len(target_id) > 128:
        raise validation_error("targetId", "targetId 不能为空且不超过 128 字符。", "required")
    resolved_id = target_id
    if target_type == "event":
        event = readable_event_by_id(db, user, target_id)
        if event is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        resolved_id = event.id
    elif target_type == "entity":
        ent = db.get(Entity, target_id)
        if ent is None or not can_read(db, user, scope_id=ent.scope_id, classification=ent.classification, object_type="entity", object_id=ent.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    elif target_type == "topic":
        topic = db.get(Topic, target_id)
        if topic is None or not can_read(db, user, scope_id=topic.scope_id, classification=topic.classification, object_type="topic", object_id=topic.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    elif target_type == "source":
        src = db.get(Source, target_id)
        if src is None or not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    label = optional_text(data, "label", max_len=255)

    def handler():
        watch = db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.target_type == target_type, Watch.target_id == resolved_id))
        if watch is None:
            watch = Watch(user_id=user.id, target_type=target_type, target_id=resolved_id, mode=mode, label=label)
            db.add(watch)
        else:
            watch.mode = mode
            if label is not None:
                watch.label = label
        db.flush()
        audit_event(db, request, user, "watch.set", "watch", watch.id, diff={"targetType": target_type, "targetId": resolved_id, "mode": mode})
        db.commit()
        return wrap(_watch_dict(watch, {"id": resolved_id, "type": target_type, "title": label or resolved_id}), request), 200

    return idempotent(db, user, request, "watch.set", {**data, "targetId": resolved_id}, handler)


@router.delete("/watches/{watch_id}")
def delete_watch(watch_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    watch = db.get(Watch, watch_id)
    if watch is None or watch.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    db.delete(watch)
    audit_event(db, request, user, "watch.delete", "watch", watch_id, diff={"targetType": watch.target_type, "targetId": watch.target_id})
    db.commit()
    return wrap({"id": watch_id, "deleted": True}, request)


@router.get("/me")
def me(request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    pref = get_preference(db, user)
    db.commit()
    collections = [_collection_payload(db, user, c) for c in db.scalars(select(Collection).where(Collection.user_id == user.id).order_by(Collection.created_at.asc())).all()]
    data = {
        "user": user_dict(db, user),
        "preferences": preference_dict(pref),
        "collections": collections,
        "views": _views_for(db, user),
        "watches": _available_watches(db, user),
        "history": _history_for(db, user, limit=20)["items"],
        "unreadInbox": _unread_inbox_count(db, user),
    }
    return wrap(data, request)
