from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    found_or_404,
    idempotent,
    iso,
    optional_text,
    parse_bool,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..db import get_db, utcnow
from ..models import (
    Event,
    EventEvidence,
    Evidence,
    PackSource,
    PollRun,
    Post,
    Scope,
    Source,
    SourcePack,
)
from ..policy import can_action, can_read, readable_condition, user_memberships
from ..security import ApiError, get_current_user
from ..serializers import pack_dict, source_dict
from ..services import collect, source_catalog

router = APIRouter()
PROVIDERS = {"rss", "json_api", "web_diff", "manual"}
RIGHTS = {"link_only", "excerpt", "licensed_full"}


def _source_response(db: DBSession, source: Source) -> dict:
    data = source_dict(source)
    data.update({
        "lastError": source.last_error,
        "lastErrorAt": iso(source.last_run_at) if source.last_error else None,
        "recentRuns": [
            {
                "id": run.id,
                "status": run.status,
                "error": run.error,
                "counts": run.counts or {},
                "suppressDelivery": run.suppress_delivery,
                "startedAt": iso(run.created_at),
                "finishedAt": iso(run.finished_at),
            }
            for run in db.scalars(
                select(PollRun).where(PollRun.source_id == source.id).order_by(PollRun.created_at.desc()).limit(10)
            ).all()
        ],
    })
    data["failures"] = [
        {"id": run.id, "status": run.status, "error": run.error, "at": iso(run.finished_at or run.created_at)}
        for run in db.scalars(
            select(PollRun).where(PollRun.source_id == source.id, PollRun.status.in_(["failed", "error"])).order_by(PollRun.created_at.desc()).limit(10)
        ).all()
    ]
    data["postCount"] = int(db.scalar(select(func.count(Post.id)).where(Post.source_id == source.id)) or 0)
    return data


def _visible_source(db: DBSession, user, source_id: str) -> Source:
    source = found_or_404(db.get(Source, source_id))
    if not can_read(db, user, scope_id=source.scope_id, classification=source.classification, object_type="source", object_id=source.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return source


def _can_manage_source(db: DBSession, user, source: Source) -> bool:
    if "admin" in (user.roles or []):
        return True
    if source.owner_id == user.id:
        return True
    return can_action(db, user, source.scope_id, "source:manage")


def _can_manage_scope_sources(db: DBSession, user, scope_id: str) -> bool:
    return "admin" in (user.roles or []) or can_action(db, user, scope_id, "source:manage")


@router.get("/sources/catalog")
def get_source_catalog(
    request: Request,
    channel: Optional[str] = None,
    category: Optional[str] = None,
    q: Optional[str] = None,
    user=Depends(get_current_user),
):
    catalog = source_catalog.load_catalog()
    all_items = catalog["sources"]
    channels_meta = catalog.get("channels") or {}
    counts = {key: {"total": 0, "default": 0} for key in channels_meta}
    for item in all_items:
        bucket = counts.setdefault(item.get("channel", "other"), {"total": 0, "default": 0})
        bucket["total"] += 1
        if item.get("defaultEnabled"):
            bucket["default"] += 1
    channels = [
        {
            "key": key,
            "label": meta.get("label", key) if isinstance(meta, dict) else key,
            "subcategories": meta.get("subcategories", []) if isinstance(meta, dict) else [],
            "count": counts.get(key, {}).get("total", 0),
            "defaultCount": counts.get(key, {}).get("default", 0),
        }
        for key, meta in channels_meta.items()
    ]
    items = list(all_items)
    if channel:
        if channel not in channels_meta:
            raise validation_error("channel", "未知的来源频道。", "invalid")
        items = [item for item in items if item.get("channel") == channel]
    categories = sorted({str(item.get("category")) for item in all_items if item.get("category")})
    if category:
        if category not in categories:
            raise validation_error("category", "未知的来源类型。", "invalid")
        items = [item for item in items if item.get("category") == category]
    needle = (q or "").strip().lower()
    if needle:
        items = [
            item for item in items
            if needle in " ".join(str(item.get(k, "")) for k in ("id", "name", "url", "notes", "subcategory", "channel", "category", "qualityTier")).lower()
        ]
    return wrap({
        "version": catalog.get("version"),
        "checkedAt": catalog.get("checkedAt"),
        "channels": channels,
        "categories": categories,
        "qualityPolicy": catalog.get("qualityPolicy") or {},
        "items": items,
        "total": len(items),
        "defaultTotal": sum(1 for item in all_items if item.get("defaultEnabled")),
        "catalogTotal": len(all_items),
    }, request)


@router.post("/sources/catalog/import")
def import_source_catalog_endpoint(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    scope_id = pick(data, "scopeId", "scope_id")
    if not isinstance(scope_id, str) or not scope_id.strip():
        raise validation_error("scopeId", "scopeId 不能为空。", "required")
    scope_id = scope_id.strip()
    if db.get(Scope, scope_id) is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not _can_manage_scope_sources(db, user, scope_id):
        raise ApiError(403, "FORBIDDEN", "无管理该范围来源的权限。")
    catalog = source_catalog.load_catalog()
    valid_channels = set((catalog.get("channels") or {}).keys())
    channels: list = []
    single_channel = pick(data, "channel")
    raw_channels = pick(data, "channels")
    if isinstance(single_channel, str) and single_channel and single_channel != "all":
        channels = [single_channel]
    elif isinstance(raw_channels, list):
        channels = [str(c) for c in raw_channels if isinstance(c, str) and c]
    if any(c not in valid_channels for c in channels):
        raise validation_error("channel", "未知的来源频道。", "invalid")
    ids = pick(data, "ids")
    if ids is not None and (not isinstance(ids, list) or any(not isinstance(i, str) or not i.strip() for i in ids)):
        raise validation_error("ids", "ids 必须是字符串数组。", "type_error")
    include_web = parse_bool(
        pick(data, "includeWeb", "include_web") if pick(data, "includeWeb", "include_web") is not None else False,
        False,
    )

    def handler():
        result = source_catalog.import_catalog(
            db,
            scope_id=scope_id,
            include_web=include_web,
            channels=channels or None,
            source_ids=ids or None,
            commit=False,
        )
        audit_event(
            db, request, user, "source.catalog.import", "source_catalog", scope_id,
            scope_id=scope_id,
            diff={
                "imported": result["imported"], "skipped": result["skipped"],
                "updated": result.get("updated", 0),
                "pausedByQuality": result.get("pausedByQuality", 0),
                "channels": channels, "includeWeb": include_web, "requestedIds": ids or [],
            },
        )
        db.commit()
        return wrap(result, request), 201

    return idempotent(db, user, request, "source.catalog.import", data, handler)


@router.get("/sources")
def list_sources(
    request: Request,
    scopeId: Optional[str] = None,
    provider: Optional[str] = None,
    state: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 100,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = parse_int(limit, "limit", default=100, minimum=1, maximum=100) or 100
    stmt = select(Source).where(readable_condition(Source, db, user))
    if scopeId:
        stmt = stmt.where(Source.scope_id == scopeId)
    if provider:
        stmt = stmt.where(Source.provider == provider)
    if state:
        stmt = stmt.where(Source.state == state)
    rows = db.scalars(stmt.order_by(Source.updated_at.desc())).all()
    needle = (q or "").strip().lower()
    if needle:
        rows = [r for r in rows if needle in (r.name + " " + r.url).lower()]
    return wrap({"items": [_source_response(db, r) for r in rows[:limit_value]], "total": len(rows)}, request)


@router.post("/sources/preview")
def preview_source_endpoint(request: Request, payload: dict = Body(default={}), user=Depends(get_current_user)):
    data = body_dict(payload)
    provider = str(data.get("provider") or "").strip()
    url = str(data.get("url") or "").strip()
    if provider not in PROVIDERS:
        raise validation_error("provider", "不支持的来源类型，仅支持 rss、json_api、web_diff、manual。", "invalid_provider")
    if not url:
        raise validation_error("url", "URL 不能为空。", "required")
    if provider != "manual":
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise validation_error("url", "仅支持 http/https 地址。", "format")
    sample = data.get("sample")
    fallback = data.get("fallback")
    if sample is not None and not isinstance(sample, str):
        raise validation_error("sample", "sample 必须是字符串。", "type_error")
    if fallback is not None and not isinstance(fallback, str):
        raise validation_error("fallback", "fallback 必须是字符串。", "type_error")
    request_headers = data.get("headers")
    if request_headers is not None and not isinstance(request_headers, dict):
        raise validation_error("headers", "headers 必须是对象。", "type_error")
    profile = data.get("headerProfile") or data.get("header_profile")
    if profile is not None and not isinstance(profile, str):
        raise validation_error("headerProfile", "headerProfile 必须是字符串。", "type_error")
    max_bytes = data.get("maxBytes", data.get("max_bytes", 2_000_000))
    if not isinstance(max_bytes, int) or max_bytes < 1_000 or max_bytes > 50_000_000:
        raise validation_error("maxBytes", "maxBytes 必须是 1000-50000000 的整数。", "range")
    try:
        result = collect.preview_source(
            provider, url, sample=sample, fallback=fallback,
            headers=request_headers, profile=profile or "rotate",
            max_bytes=max_bytes,
        )
    except collect.CollectError as exc:
        raise ApiError(422, "PREVIEW_FAILED", str(exc))
    result["dryRun"] = True
    result["written"] = 0
    result["sideEffects"] = 0
    return wrap(result, request)


@router.post("/sources")
def create_source(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    provider = str(data.get("provider") or "").strip()
    if provider not in PROVIDERS:
        raise validation_error("provider", "不支持的来源类型，仅支持 rss、json_api、web_diff、manual。", "invalid_provider")
    name = require_text(data, "name", "来源名称", 160)
    url = require_text(data, "url", "来源地址", 1024)
    if provider != "manual":
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise validation_error("url", "仅支持 http/https 地址。", "format")
    rights = str(data.get("rights") or "excerpt")
    if rights not in RIGHTS:
        raise validation_error("rights", "rights 必须是 link_only、excerpt 或 licensed_full。", "invalid")
    scope_id = pick(data, "scopeId", "scope_id")
    if not scope_id:
        for membership in user_memberships(db, user.id):
            if can_action(db, user, membership.scope_id, "source:manage"):
                scope_id = membership.scope_id
                break
    if not scope_id:
        default = db.get(Scope, "company")
        scope_id = default.id if default is not None else None
    scope = db.get(Scope, scope_id) if scope_id else None
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not _can_manage_scope_sources(db, user, scope_id):
        raise ApiError(403, "FORBIDDEN", "需要该范围的来源管理权限或管理员权限。")
    schedule = parse_int(pick(data, "scheduleSeconds", "schedule"), "scheduleSeconds", default=3600, minimum=0, maximum=2_592_000) or 0
    config = data.get("config") or {}
    if not isinstance(config, dict):
        raise validation_error("config", "config 必须是对象。", "type_error")
    normalized = collect.canonical_url(url).lower() if url else name.lower()
    duplicate = db.scalar(
        select(Source).where(Source.scope_id == scope_id, Source.provider == provider, Source.normalized_key == normalized)
    )
    if duplicate is not None:
        raise ApiError(409, "SOURCE_EXISTS", "该范围内已存在相同地址和类型的来源。")
    classification = data.get("classification") or ("restricted" if scope.kind == "project" else "internal")
    if classification not in ("internal", "restricted"):
        raise validation_error("classification", "classification 必须是 internal 或 restricted。", "invalid")

    def handler():
        source = Source(
            name=name,
            provider=provider,
            url=url,
            normalized_key=normalized,
            scope_id=scope_id,
            owner_id=user.id,
            rights=rights,
            schedule_seconds=schedule,
            state="active",
            config=config,
            cursor={},
            classification=classification,
        )
        db.add(source)
        db.flush()
        audit_event(db, request, user, "source.create", "source", source.id, scope_id=scope_id, diff={"provider": provider, "rights": rights, "scheduleSeconds": schedule})
        db.commit()
        return wrap(_source_response(db, source), request), 201

    return idempotent(db, user, request, "source.create", data, handler)


@router.get("/sources/{source_id}")
def get_source(source_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    source = _visible_source(db, user, source_id)
    data = _source_response(db, source)
    data["recentPosts"] = [
        {
            "id": p.id, "title": p.title, "publishedAt": iso(p.published_at), "observedAt": iso(p.observed_at),
            "contentLevel": p.content_level, "currentRev": p.current_rev, "isHistorical": p.is_historical,
            "url": p.canonical_url,
        }
        for p in db.scalars(select(Post).where(Post.source_id == source.id).order_by(Post.observed_at.desc()).limit(5)).all()
    ]
    return wrap(data, request)


@router.patch("/sources/{source_id}")
def update_source(
    source_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    source = _visible_source(db, user, source_id)
    if not _can_manage_source(db, user, source):
        raise ApiError(403, "FORBIDDEN", "需要该来源范围的管理权限。")

    def handler():
        changed = []
        state = pick(data, "state", "status")
        if state is not None:
            if state not in ("active", "paused"):
                raise validation_error("state", "来源状态只能是 active 或 paused。", "invalid")
            source.state = state
            if state == "active":
                source.consecutive_failures = 0
                source.last_error = None
            changed.append("state")
        if "name" in data:
            source.name = require_text(data, "name", "来源名称", 160)
            changed.append("name")
        if any(k in data for k in ("scheduleSeconds", "schedule")):
            source.schedule_seconds = parse_int(pick(data, "scheduleSeconds", "schedule"), "scheduleSeconds", default=source.schedule_seconds, minimum=0, maximum=2_592_000) or 0
            changed.append("scheduleSeconds")
        if "config" in data:
            if not isinstance(data["config"], dict):
                raise validation_error("config", "config 必须是对象。", "type_error")
            merged = dict(source.config or {})
            merged.update(data["config"])
            source.config = merged
            changed.append("config")
        if not changed:
            raise validation_error("body", "没有可更新的字段。", "empty")
        audit_event(db, request, user, "source.update", "source", source.id, scope_id=source.scope_id, diff={"fields": changed, "state": source.state})
        db.commit()
        return wrap(_source_response(db, source), request), 200

    return idempotent(db, user, request, f"source.update:{source.id}", data, handler)


def _items_for_backfill(source: Source, data: dict) -> tuple[list, int]:
    items_in = data.get("items")
    sample = data.get("sample")
    raw_items = None
    if items_in is not None:
        if not isinstance(items_in, list) or any(not isinstance(i, dict) for i in items_in):
            raise validation_error("items", "items 必须是对象数组。", "type_error")
        raw_items = list(items_in)
    elif isinstance(sample, str) and sample.strip():
        try:
            if source.provider == "rss":
                raw_items = collect.parse_rss(sample, source.url)
            elif source.provider == "json_api":
                raw_items = collect.parse_json_api(sample)
            elif source.provider == "web_diff":
                raw_items = collect.parse_web_diff(data.get("fallback") or "", sample, source.url)
            else:
                raise collect.CollectError("manual 来源补采需要提供 items。")
        except collect.CollectError as exc:
            raise ApiError(422, "BACKFILL_FAILED", str(exc))
    else:
        raise validation_error("items", "请提供 items 或 sample。", "required")
    limit = parse_int(data.get("limit"), "limit", default=100, minimum=1, maximum=500) or 100
    try:
        normalized = [collect.normalize_item(item, idx) for idx, item in enumerate(raw_items)]
    except collect.CollectError as exc:
        raise ApiError(422, "BACKFILL_FAILED", str(exc))
    outside = 0
    days = data.get("days")
    if days is not None:
        days_value = parse_int(days, "days", default=7, minimum=1, maximum=3650) or 7
        normalized, outside = collect.apply_history_window(normalized, days=days_value, limit=limit)
    else:
        normalized = normalized[:limit]
    return normalized, outside


@router.post("/sources/{source_id}/backfills")
def backfill_source(
    source_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    source = _visible_source(db, user, source_id)
    if not _can_manage_source(db, user, source):
        raise ApiError(403, "FORBIDDEN", "需要该来源范围的管理权限。")

    def handler():
        items, outside = _items_for_backfill(source, data)
        try:
            result = collect.ingest_items(db, source=source, items=items, historical=True, suppress_delivery=True)
        except collect.CollectError as exc:
            db.rollback()
            raise ApiError(422, "BACKFILL_FAILED", str(exc))
        summary = {
            "sourceId": source.id,
            "created": result["createdPosts"],
            "createdPosts": result["createdPosts"],
            "updatedRevisions": result["updatedRevisions"],
            "skipped": result["skipped"],
            "rejectedByQuality": result.get("rejectedByQuality", 0),
            "qualityRejections": result.get("qualityRejections", {}),
            "suppressDelivery": True,
            "suppressedDeliveries": True,
            "outsideWindow": outside,
            "totalReceived": len(items) + outside,
            "historical": True,
            "eventsCreated": 0,
        }
        audit_event(
            db, request, user, "source.backfill", "source", source.id, scope_id=source.scope_id,
            diff={
                "created": summary["created"], "skipped": summary["skipped"],
                "rejectedByQuality": summary["rejectedByQuality"],
                "suppressDelivery": True, "outsideWindow": outside,
            },
        )
        db.commit()
        return wrap(summary, request), 200

    return idempotent(db, user, request, f"source.backfill:{source.id}", data, handler)


@router.get("/packs")
def list_packs(
    request: Request,
    scopeId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    stmt = select(SourcePack).where(readable_condition(SourcePack, db, user))
    if scopeId:
        stmt = stmt.where(SourcePack.scope_id == scopeId)
    rows = db.scalars(stmt.order_by(SourcePack.created_at.asc())).all()
    return wrap({"items": [pack_dict(db, p, user) for p in rows], "total": len(rows)}, request)


@router.post("/packs")
def create_pack(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    name = require_text(data, "name", "来源组名称", 120)
    scope_id = pick(data, "scopeId", "scope_id") or "company"
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not _can_manage_scope_sources(db, user, scope_id):
        raise ApiError(403, "FORBIDDEN", "需要该范围的来源管理权限或管理员权限。")
    if db.scalar(select(SourcePack).where(SourcePack.scope_id == scope_id, SourcePack.name == name)) is not None:
        raise ApiError(409, "PACK_EXISTS", "该范围内已存在同名来源组。")
    source_ids = pick(data, "sourceIds", "source_ids") or []
    if not isinstance(source_ids, list):
        raise validation_error("sourceIds", "sourceIds 必须是数组。", "type_error")
    for sid in source_ids:
        src = db.get(Source, sid)
        if src is None or not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    def handler():
        pack = SourcePack(
            name=name,
            scope_id=scope_id,
            description=optional_text(data, "description"),
            enabled=bool(data.get("enabled", True)),
        )
        db.add(pack)
        db.flush()
        for sid in dict.fromkeys(source_ids):
            db.add(PackSource(pack_id=pack.id, source_id=sid))
        audit_event(db, request, user, "pack.create", "pack", pack.id, scope_id=scope_id, diff={"sourceCount": len(set(source_ids))})
        db.commit()
        return wrap(pack_dict(db, pack, user), request), 201

    return idempotent(db, user, request, "pack.create", data, handler)


def _visible_pack(db: DBSession, user, pack_id: str) -> SourcePack:
    pack = found_or_404(db.get(SourcePack, pack_id))
    if not can_read(db, user, scope_id=pack.scope_id, classification="internal", object_type="pack", object_id=pack.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return pack


@router.put("/packs/{pack_id}/members")
def set_pack_members(
    pack_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    pack = _visible_pack(db, user, pack_id)
    if not _can_manage_scope_sources(db, user, pack.scope_id):
        raise ApiError(403, "FORBIDDEN", "需要该范围的来源管理权限或管理员权限。")
    source_ids = pick(data, "sourceIds", "source_ids")
    if not isinstance(source_ids, list):
        raise validation_error("sourceIds", "sourceIds 必须是数组。", "type_error")
    for sid in source_ids:
        src = db.get(Source, sid)
        if src is None or not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    def handler():
        old = list(db.scalars(select(PackSource.source_id).where(PackSource.pack_id == pack.id)).all())
        for link in db.scalars(select(PackSource).where(PackSource.pack_id == pack.id)).all():
            db.delete(link)
        db.flush()
        for sid in dict.fromkeys(source_ids):
            db.add(PackSource(pack_id=pack.id, source_id=sid))
        audit_event(db, request, user, "pack.members.update", "pack", pack.id, scope_id=pack.scope_id, diff={"beforeCount": len(old), "afterCount": len(set(source_ids)), "empty": len(source_ids) == 0})
        db.commit()
        return wrap(pack_dict(db, pack, user), request), 200

    return idempotent(db, user, request, f"pack.members:{pack.id}", data, handler)


@router.get("/packs/{pack_id}/impact")
def pack_impact(pack_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    pack = _visible_pack(db, user, pack_id)
    from ..models import PackSource

    source_ids = list(db.scalars(select(PackSource.source_id).where(PackSource.pack_id == pack.id)).all())
    readable_sources = []
    for sid in source_ids:
        src = db.get(Source, sid)
        if src and can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
            readable_sources.append(src)
    post_count = 0
    if readable_sources:
        post_count = int(db.scalar(select(func.count(Post.id)).where(Post.source_id.in_([s.id for s in readable_sources]))) or 0)
    return wrap({
        "packId": pack.id,
        "name": pack.name,
        "scopeId": pack.scope_id,
        "sourceCount": len(source_ids),
        "accessibleSourceCount": len(readable_sources),
        "empty": len(source_ids) == 0,
        "matchesAll": False,
        "postCount": post_count,
        "enabled": pack.enabled,
        "note": "来源组为空时将匹配零条内容，不会回退到全部来源。" if not source_ids else "来源组仅匹配所列来源；移除来源后不会回退到全部来源。",
        "sources": [{"id": s.id, "name": s.name, "state": s.state} for s in readable_sources],
    }, request)
