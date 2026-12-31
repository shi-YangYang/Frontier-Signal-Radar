from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import and_, case, func, or_, select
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
    parse_dt,
    pick,
    query_hash,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, utcnow
from ..domain import (
    current_revision,
    notify_user,
    readable_event_by_id,
    resolve_event,
    reviewers_for_scope,
)
from ..models import (
    Comment,
    Event,
    EventEvidence,
    EventRevision,
    Evidence,
    Impact,
    InboxItem,
    Post,
    Preference,
    Profile,
    ProfileRevision,
    Review,
    Scope,
    Source,
    Task,
    Watch,
)
from ..policy import can_read, readable_condition
from ..security import ApiError, get_current_user
from ..serializers import (
    comment_dict,
    event_channel_map,
    event_item,
    event_revision_dict,
    evidence_rows_for_event,
    evidence_dict,
    impact_dict,
    post_dict,
    task_dict,
)
from ..services import ai, ai_enrichment, model_gateway, scoring
from ..services.content_quality import VALID_CHANNELS as CONTENT_CHANNELS

router = APIRouter()
MIN_ISO = "0001-01-01T00:00:00+00:00"
VERIFICATIONS = {"pending", "verified", "disputed", "withdrawn"}
SORTS = {"latest", "importance"}
VIEWS = {"mine", "team", "company", "all"}


def _event_base_stmt(user, db: DBSession):
    return select(Event).where(
        readable_condition(Event, db, user),
        Event.status == "active",
        Event.merged_into_id.is_(None),
        Event.verification != "withdrawn",
    )


def _event_ts(event: Event) -> str:
    dt = event.first_published_at
    if dt is None:
        return MIN_ISO
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _event_sort_key(event: Event, sort: str) -> tuple:
    if sort == "importance":
        return (float(event.score or 0.0), _event_ts(event), event.id)
    return (_event_ts(event), event.id)


def _event_followed(db: DBSession, user, event: Event, watches: Optional[List[Watch]] = None) -> bool:
    watches = watches if watches is not None else list(db.scalars(select(Watch).where(Watch.user_id == user.id)).all())
    topic_ids = {w.target_id for w in watches if w.target_type == "topic"}
    for w in watches:
        if w.target_type == "event" and w.target_id == event.id:
            return True
        if w.target_type == "entity" and event.subject_entity_id and w.target_id == event.subject_entity_id:
            return True
    if topic_ids:
        from ..domain import topics_for_event

        if any(t.id in topic_ids for t in topics_for_event(db, user, event)):
            return True
    return False


def _query_events(
    db: DBSession,
    user,
    *,
    scopeId: Optional[str] = None,
    view: str = "all",
    sort: str = "latest",
    verification: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 30,
    q: Optional[str] = None,
    channel: Optional[str] = None,
) -> dict:
    view = (view or "all").lower()
    sort = (sort or "latest").lower()
    if view not in VIEWS:
        raise validation_error("view", "view 必须是 mine、team、company 或 all。", "invalid")
    if sort not in SORTS:
        raise validation_error("sort", "sort 必须是 latest 或 importance。", "invalid")
    if verification:
        if verification not in VERIFICATIONS:
            raise validation_error("verification", "verification 值无效。", "invalid")
    if channel and channel not in CONTENT_CHANNELS:
        raise validation_error("channel", "channel 必须是 ai_dev、hardtech、product_business 或 industry。", "invalid")
    limit_value = limit_param(limit, default=30)
    qh = query_hash({"scopeId": scopeId, "view": view, "sort": sort, "verification": verification, "q": (q or "").strip().lower(), "channel": channel})
    cursor_data = decode_cursor(cursor)
    cursor_key = None
    if cursor_data is not None:
        if cursor_data.get("v") != 1 or cursor_data.get("pv") != user.policy_version or cursor_data.get("qh") != qh or cursor_data.get("sort") != sort:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
        cursor_key = cursor_data.get("key")
        if not isinstance(cursor_key, list):
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")

    rows = list(db.scalars(_event_base_stmt(user, db).order_by(Event.created_at.desc())).all())
    channel_map = event_channel_map(db, [e.id for e in rows])
    if channel:
        rows = [e for e in rows if channel in channel_map.get(e.id, [])]
    if scopeId:
        rows = [e for e in rows if e.scope_id == scopeId]
    if verification:
        rows = [e for e in rows if e.verification == verification]
    needle = (q or "").strip().lower()
    if needle:
        rows = [
            e for e in rows
            if needle in " ".join(str(x or "") for x in (e.title, e.headline, e.summary, e.subject, e.object)).lower()
        ]
    scope_kinds = {s.id: s.kind for s in db.scalars(select(Scope)).all()}
    if view == "company":
        rows = [e for e in rows if scope_kinds.get(e.scope_id) == "company"]
    elif view == "team":
        rows = [e for e in rows if scope_kinds.get(e.scope_id) != "personal"]
    elif view == "mine":
        watches = list(db.scalars(select(Watch).where(Watch.user_id == user.id)).all())
        rows = [e for e in rows if scope_kinds.get(e.scope_id) == "personal" or _event_followed(db, user, e, watches)]

    rows.sort(key=lambda e: _event_sort_key(e, sort), reverse=True)
    if cursor_key is not None:
        try:
            ckey = tuple(cursor_key)
            rows = [e for e in rows if _event_sort_key(e, sort) < ckey]
        except Exception:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
    total = len(rows)
    page = rows[:limit_value]
    has_more = len(rows) > limit_value
    next_cursor = None
    if page and has_more:
        next_cursor = encode_cursor({
            "v": 1,
            "pv": user.policy_version,
            "qh": qh,
            "sort": sort,
            "key": list(_event_sort_key(page[-1], sort)),
        })
    items = [event_item(db, user, e, channel_map=channel_map) for e in page]
    return {"items": items, "total": total, "nextCursor": next_cursor}


@router.get("/events")
def list_events(
    request: Request,
    scopeId: Optional[str] = None,
    view: str = "all",
    sort: str = "latest",
    verification: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 30,
    q: Optional[str] = None,
    channel: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    result = _query_events(db, user, scopeId=scopeId, view=view, sort=sort, verification=verification, cursor=cursor, limit=limit, q=q, channel=channel)
    return wrap(result, request, result["nextCursor"])


def _readable_evidence_for_event(db: DBSession, user, event: Event) -> tuple:
    output = []
    for link, evidence, post, source in evidence_rows_for_event(db, event):
        if not can_read(
            db, user, scope_id=evidence.scope_id, classification=evidence.classification,
            object_type="evidence", object_id=evidence.id,
        ):
            continue
        item = evidence_dict(db, evidence, link_stance=link.stance)
        item["eventEvidenceId"] = link.id
        item["assertion"] = link.assertion
        item["stance"] = link.stance
        output.append(item)
    return output


def _event_impacts(db: DBSession, user, event: Event) -> tuple:
    rows = db.scalars(
        select(Impact)
        .join(ProfileRevision, ProfileRevision.id == Impact.profile_revision_id)
        .join(EventRevision, EventRevision.id == Impact.event_revision_id)
        .where(EventRevision.event_id == event.id, Impact.status == "active")
        .order_by(Impact.created_at.desc())
    ).all()
    accessible = []
    for impact in rows:
        if can_read(db, user, scope_id=impact.scope_id, classification=impact.classification, object_type="impact", object_id=impact.id):
            accessible.append(impact_dict(db, impact, user=user))
    reason = None
    if not accessible:
        profiles = db.scalars(select(Profile).where(Profile.status == "active")).all()
        readable_profiles = [
            p for p in profiles
            if can_read(db, user, scope_id=p.scope_id, classification=p.classification, owner_id=p.owner_id, object_type="profile", object_id=p.id)
        ]
        expired = []
        for p in readable_profiles:
            rev = db.get(ProfileRevision, p.current_revision_id) if p.current_revision_id else None
            if rev and rev.expiry is not None:
                exp = rev.expiry.replace(tzinfo=timezone.utc) if rev.expiry.tzinfo is None else rev.expiry
                if exp < utcnow():
                    expired.append(p)
        if not readable_profiles:
            reason = "暂无当前身份可用的有效画像。"
        elif len(expired) == len(readable_profiles):
            reason = "画像已过期，暂停新判断；请先由同范围另一名审核人复核画像。"
        else:
            reason = "尚未针对当前事件修订生成影响分析。"
    return accessible, reason


def _event_detail(db: DBSession, user, raw: Event) -> dict:
    if raw is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_read(db, user, scope_id=raw.scope_id, classification=raw.classification, owner_id=raw.owner_id, object_type="event", object_id=raw.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    event = resolve_event(db, raw.id) or raw
    if not can_read(db, user, scope_id=event.scope_id, classification=event.classification, owner_id=event.owner_id, object_type="event", object_id=event.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    revision = current_revision(db, event)
    evidence_list = _readable_evidence_for_event(db, user, event)
    readable_ev_ids = {item["id"] for item in evidence_list}
    facts = []
    if revision is not None:
        for idx, fact in enumerate(revision.facts or []):
            if isinstance(fact, str):
                facts.append({"id": f"fact-{idx + 1}", "statement": fact, "evidenceIds": [], "verification": revision.verification})
                continue
            if not isinstance(fact, dict):
                continue
            ev_ids = [eid for eid in (fact.get("evidenceIds") or []) if eid in readable_ev_ids]
            if fact.get("evidenceIds") and not ev_ids:
                continue
            facts.append({
                "id": fact.get("id") or f"fact-{idx + 1}",
                "statement": fact.get("statement") or "",
                "evidenceIds": ev_ids,
                "verification": fact.get("verification") or revision.verification,
            })
        unresolved = list(revision.unresolved or [])
    else:
        unresolved = []
    impacts, impact_reason = _event_impacts(db, user, event)
    comments = []
    for comment in db.scalars(select(Comment).where(Comment.object_type == "event", Comment.object_id == event.id).order_by(Comment.created_at.asc())).all():
        if can_read(db, user, scope_id=comment.visibility_scope_id, classification=comment.classification, owner_id=comment.author_id, object_type="comment", object_id=comment.id):
            comments.append(comment_dict(db, comment))
    tasks = []
    for task in db.scalars(select(Task).where(Task.event_id == event.id).order_by(Task.created_at.desc())).all():
        if can_read(db, user, scope_id=task.scope_id, classification=task.classification, owner_id=task.creator_id, object_type="task", object_id=task.id):
            tasks.append(task_dict(db, task))
    revisions = []
    for rev in db.scalars(select(EventRevision).where(EventRevision.event_id == event.id).order_by(EventRevision.rev.desc())).all():
        revisions.append({
            "id": rev.id, "rev": rev.rev, "headline": rev.headline, "summary": rev.summary,
            "verification": rev.verification, "score": rev.score, "status": rev.status,
            "changeReason": rev.change_reason, "createdBy": rev.created_by, "createdAt": iso(rev.created_at),
            "facts": rev.facts or [], "unresolved": rev.unresolved or [],
        })
    related_rows = db.scalars(
        select(Event).where(
            readable_condition(Event, db, user),
            Event.id != event.id,
            Event.status == "active",
            Event.merged_into_id.is_(None),
            or_(Event.subject_entity_id == event.subject_entity_id, Event.subject == event.subject) if event.subject_entity_id else (Event.subject == event.subject),
        ).limit(5)
    ).all()
    related = [event_item(db, user, r) for r in related_rows]
    data = {
        "event": event_item(db, user, event),
        "currentRevision": event_revision_dict(revision) if revision else None,
        "facts": facts,
        "unresolved": unresolved,
        "evidence": evidence_list,
        "impacts": impacts,
        "impactReason": impact_reason,
        "comments": comments,
        "tasks": tasks,
        "revisions": revisions,
        "related": related,
        "evidenceCount": len(evidence_list),
        "originCount": len({item.get("originFamily") for item in evidence_list if item.get("originFamily")}),
    }
    if raw.id != event.id:
        data["redirectedFrom"] = raw.id
        data["mergedIntoId"] = event.id
    return data


@router.get("/events/{event_id}")
def get_event(event_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    raw = db.get(Event, event_id)
    return wrap(_event_detail(db, user, raw), request)


@router.get("/events/{event_id}/revisions")
def event_revisions(event_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    raw = db.get(Event, event_id)
    event = readable_event_by_id(db, user, event_id)
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    rows = db.scalars(select(EventRevision).where(EventRevision.event_id == event.id).order_by(EventRevision.rev.desc())).all()
    return wrap({"eventId": event.id, "items": [event_revision_dict(r) for r in rows], "total": len(rows), "redirectedFrom": raw.id if raw and raw.id != event.id else None}, request)


@router.get("/events/{event_id}/impacts")
def get_event_impacts(event_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    event = readable_event_by_id(db, user, event_id)
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    impacts, reason = _event_impacts(db, user, event)
    return wrap({"eventId": event.id, "items": impacts, "total": len(impacts), "reason": reason}, request)


def _analysis_budget_guard(db: DBSession) -> dict:
    budget = ai.budget_status(db)
    if budget.get("paused"):
        raise ApiError(
            503, "MODEL_BUDGET_EXHAUSTED",
            "模型预算已用尽，智能分析已暂停；关键词检索与人工报告仍可使用。",
            retryable=True, budgetStatus=budget,
        )
    return budget


def _rules_impact(
    db: DBSession,
    user,
    event: Event,
    revision: EventRevision,
    profile: Profile,
    profile_rev: ProfileRevision,
) -> tuple:
    existing = db.scalar(
        select(Impact).where(
            Impact.event_revision_id == revision.id,
            Impact.profile_revision_id == profile_rev.id,
            Impact.analysis_version == "rules-v1",
            Impact.status == "active",
        )
    )
    if existing is not None:
        return existing, True
    evidence_ids = [ev.id for ev in ai_enrichment.readable_event_evidence(db, user, event)]
    deps = profile_rev.dependencies if isinstance(profile_rev.dependencies, dict) else {}
    dep_text = "、".join(str(x) for x in (deps.get("products") or []) + (deps.get("workloads") or [])) or "画像声明的依赖项"
    hypothesis = (
        f"基于画像「{profile.name}」，事件「{event.headline}」若作用于{dep_text}，"
        f"可能带来与该依赖相关的条件化影响；本判断由离线规则生成，不推断未给出的总量或总成本。"
    )
    condition = f"仅当团队成员在「{profile_rev.region or '画像约定地区'}」使用{dep_text}且事件适用范围与现行口径一致时成立。"
    check = (
        f"核对事件生效日（{iso(event.effective_at) or '未明确'}）、计价口径、实际用量与迁移成本；"
        "由团队负责人确认真实影响后再用于决策。"
    )
    impact = Impact(
        event_revision_id=revision.id,
        profile_revision_id=profile_rev.id,
        scope_id=profile.scope_id,
        classification=profile.classification,
        hypothesis=hypothesis,
        condition=condition,
        check=check,
        evidence_ids=evidence_ids,
        status="active",
        generated_by="rules",
        model="offline-rules",
        analysis_version="rules-v1",
    )
    db.add(impact)
    db.flush()
    return impact, False


def _generate_impact(db: DBSession, user, event: Event, profile: Optional[Profile]) -> tuple:
    if profile is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_read(db, user, scope_id=profile.scope_id, classification=profile.classification, owner_id=profile.owner_id, object_type="profile", object_id=profile.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    revision = current_revision(db, event)
    if revision is None:
        raise ApiError(409, "EVENT_REVISION_MISSING", "事件缺少当前修订，无法生成影响分析。")
    profile_rev = db.get(ProfileRevision, profile.current_revision_id) if profile.current_revision_id else None
    if profile.status != "active" or profile_rev is None or profile_rev.status != "active":
        raise ApiError(409, "PROFILE_NOT_ACTIVE", "画像未生效或尚未通过复核，不能生成影响分析。")
    expiry = profile_rev.expiry
    if expiry is not None:
        exp = expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry.astimezone(timezone.utc)
        if exp <= utcnow():
            raise ApiError(409, "PROFILE_EXPIRED", "画像已过期，暂停新判断；请复核后再生成影响分析。")
    _analysis_budget_guard(db)
    config = model_gateway.resolve_model_config(db)
    if not config.get("enabled"):
        impact, reused = _rules_impact(db, user, event, revision, profile, profile_rev)
        return impact, reused, {
            "degraded": False, "degradedReason": None, "analysisRunId": None,
            "gaps": [], "impacts": [impact], "model": "offline-rules",
        }

    event_revision = f"{event.id}-r{event.current_rev}"
    model_requested = str(config.get("model") or "offline-rules")
    input_refs = [
        {"eventId": event.id, "rev": event.current_rev},
        {"profileId": profile.id, "profileRevisionId": profile_rev.id},
    ]
    cache_key = f"impact:{event.id}:r{event.current_rev}:{profile_rev.id}:{model_requested}"[:128]
    existing = db.scalar(
        select(Impact)
        .where(
            Impact.event_revision_id == revision.id,
            Impact.profile_revision_id == profile_rev.id,
            Impact.analysis_version == "v2",
            Impact.status == "active",
        )
        .order_by(Impact.created_at.desc())
    )
    if existing is not None:
        return existing, True, {
            "degraded": False, "degradedReason": None, "analysisRunId": None,
            "gaps": [], "impacts": [existing], "model": existing.model,
        }

    def record(
        *,
        status: str,
        validation: dict,
        output: dict,
        error: Optional[str] = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
        model: str = "offline-rules",
    ) -> str:
        run = ai_enrichment.record_run(
            db,
            task="impact",
            scope_id=profile.scope_id,
            classification=profile.classification,
            input_refs=input_refs,
            model=model,
            prompt_rev=ai_enrichment.IMPACT_PROMPT_REV,
            status=status,
            validation=validation,
            output=output,
            cache_key=cache_key,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            created_by=user.id,
            error=error,
        )
        return run.id

    def degraded_info(impact: Impact, reused: bool, *, reason: str, error_code: str, **run_stats) -> tuple:
        run_id = record(
            status="degraded",
            validation=ai_enrichment.validation_metadata(
                ok=False,
                attempts=int(run_stats.pop("attempts", 0)),
                fallback=True,
                reason=error_code,
                model_requested=model_requested,
            ),
            output={
                "eventId": event.id,
                "eventRevision": event_revision,
                "profileRevisionId": profile_rev.id,
                "impactIds": [impact.id],
            },
            error=error_code,
            **run_stats,
        )
        return impact, reused, {
            "degraded": True, "degradedReason": reason, "analysisRunId": run_id,
            "gaps": [], "impacts": [impact], "model": "offline-rules",
        }

    model_evidence = ai_enrichment.readable_event_evidence(db, user, event, require_quote=True, for_model=True)
    if profile.classification == "restricted" or event.classification == "restricted":
        impact, reused = _rules_impact(db, user, event, revision, profile, profile_rev)
        return degraded_info(
            impact, reused,
            reason="受限内容不发送给外部模型，已降级为离线规则生成。",
            error_code="RESTRICTED_CONTENT_LOCAL_ONLY",
            attempts=0,
        )
    if not model_evidence:
        impact, reused = _rules_impact(db, user, event, revision, profile, profile_rev)
        return degraded_info(
            impact, reused,
            reason="当前事件没有可供模型使用的可读证据，已降级为离线规则生成。",
            error_code="MODEL_NO_EVIDENCE",
            attempts=0,
        )
    try:
        outcome = ai_enrichment.generate_impacts(
            config=config,
            user=user,
            event=event,
            profile=profile,
            profile_rev=profile_rev,
            evidences=model_evidence,
        )
    except ai_enrichment.ModelInvocationError as exc:
        impact, reused = _rules_impact(db, user, event, revision, profile, profile_rev)
        return degraded_info(
            impact, reused,
            reason="模型调用失败或输出未通过校验，已降级为离线规则生成；请以证据与人工复核为准。",
            error_code=exc.code,
            attempts=exc.attempts,
            tokens_in=exc.tokens_in,
            tokens_out=exc.tokens_out,
            cost_usd=exc.cost_usd,
            latency_ms=exc.latency_ms,
        )
    payload = outcome["payload"]
    impacts: List[Impact] = []
    for item in payload["impacts"]:
        impact = Impact(
            event_revision_id=revision.id,
            profile_revision_id=profile_rev.id,
            scope_id=profile.scope_id,
            classification=profile.classification,
            hypothesis=item["hypothesis"],
            condition=item["condition"],
            check=item["check"],
            evidence_ids=list(item["evidenceIds"]),
            status="active",
            generated_by="model",
            model=outcome["model"],
            analysis_version="v2",
        )
        db.add(impact)
        db.flush()
        impacts.append(impact)
    run_id = record(
        status="succeeded",
        validation=ai_enrichment.validation_metadata(
            ok=True,
            attempts=outcome["attempts"],
            repaired=outcome["repaired"],
            fallback=False,
        ),
        output={
            "eventId": event.id,
            "eventRevision": event_revision,
            "profileRevisionId": profile_rev.id,
            "impactIds": [impact.id for impact in impacts],
            "impactCount": len(impacts),
        },
        model=outcome["model"],
        tokens_in=outcome["tokens_in"],
        tokens_out=outcome["tokens_out"],
        cost_usd=outcome["cost_usd"],
        latency_ms=outcome["latency_ms"],
    )
    info = {
        "degraded": False, "degradedReason": None, "analysisRunId": run_id,
        "gaps": list(payload.get("gaps") or []), "impacts": impacts, "model": outcome["model"],
        "eventRevisionId": revision.id, "profileRevisionId": profile_rev.id, "profileRev": profile_rev.rev,
    }
    return (impacts[0] if impacts else None), False, info


@router.post("/events/{event_id}/impacts/generate")
def generate_event_impact(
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
    profile_id = pick(data, "profileId", "profile_id")
    if not profile_id:
        raise validation_error("profileId", "请指定画像。", "required")

    def handler():
        profile = db.get(Profile, profile_id)
        impact, reused, info = _generate_impact(db, user, event, profile)
        if not reused or info.get("analysisRunId") is not None:
            if not reused:
                audit_event(
                    db, request, user, "impact.generate", "impact",
                    impact.id if impact is not None else (info.get("analysisRunId") or profile_id),
                    scope_id=impact.scope_id if impact is not None else event.scope_id,
                    diff={
                        "eventId": event.id,
                        "eventRevisionId": impact.event_revision_id if impact is not None else info.get("eventRevisionId"),
                        "profileRevisionId": impact.profile_revision_id if impact is not None else info.get("profileRevisionId"),
                        "generatedBy": impact.generated_by if impact is not None else "model",
                        "model": info.get("model"),
                        "degraded": bool(info.get("degraded")),
                        "analysisRunId": info.get("analysisRunId"),
                    },
                )
            db.commit()
        if impact is not None:
            payload_out = {
                **impact_dict(db, impact, user=user),
                "reused": reused,
                "generated": not reused,
                "degraded": bool(info.get("degraded")),
                "degradedReason": info.get("degradedReason"),
                "analysisRunId": info.get("analysisRunId"),
            }
            if info.get("gaps"):
                payload_out["gaps"] = info["gaps"]
            if info.get("impacts") and len(info["impacts"]) > 1:
                payload_out["impacts"] = [impact_dict(db, item, user=user) for item in info["impacts"]]
            return wrap(payload_out, request), (200 if reused else 201)
        payload_out = {
            "id": None,
            "eventRevisionId": info.get("eventRevisionId"),
            "profileRevisionId": info.get("profileRevisionId"),
            "profileId": profile.id if profile is not None else None,
            "profileName": profile.name if profile is not None else None,
            "profileRev": info.get("profileRev"),
            "scopeId": profile.scope_id if profile is not None else None,
            "classification": profile.classification if profile is not None else None,
            "hypothesis": "", "condition": "", "check": "", "evidenceIds": [], "status": "none",
            "generatedBy": "model", "model": info.get("model"), "analysisVersion": "v2",
            "profileExpired": False, "profileExpiry": None, "profileReviewedBy": None,
            "createdAt": None, "updatedAt": None,
            "reused": False, "generated": False,
            "degraded": bool(info.get("degraded")),
            "degradedReason": info.get("degradedReason"),
            "analysisRunId": info.get("analysisRunId"),
            "gaps": info.get("gaps") or [],
            "impacts": [],
        }
        return wrap(payload_out, request), 201

    return idempotent(db, user, request, f"impact.generate:{event.id}", data, handler)


@router.post("/events/{event_id}/impacts")
def generate_event_impact_alias(
    event_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    return generate_event_impact(event_id, request, payload, user, db)


@router.post("/events/{event_id}/analysis")
def analyze_event(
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
    raw_language = pick(data, "language")
    language = "zh-CN" if raw_language in (None, "") else raw_language
    if language != "zh-CN":
        raise validation_error("language", "仅支持 zh-CN。", "invalid")
    _analysis_budget_guard(db)

    def handler():
        result = ai_enrichment.analyze_event_proposal(db, user, event, language=language)
        audit_event(
            db, request, user, "event.analysis.generate", "event", event.id, scope_id=event.scope_id,
            diff={
                "eventRevision": result["eventRevision"],
                "model": result["model"],
                "degraded": result["degraded"],
                "analysisRunId": result["analysisRunId"],
            },
        )
        db.commit()
        return wrap(result, request), 201

    return idempotent(db, user, request, f"event.analysis:{event.id}", data, handler)


@router.post("/events/{event_id}/corrections")
def create_correction(
    event_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    event = db.get(Event, event_id)
    if event is None or not can_read(db, user, scope_id=event.scope_id, classification=event.classification, owner_id=event.owner_id, object_type="event", object_id=event.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    kind = str(data.get("kind") or "").strip()
    allowed = {"fact_error", "new_evidence", "retraction", "conflict", "other", "correction"}
    if kind not in allowed:
        raise validation_error("kind", "纠错类型无效。", "invalid")
    description = require_text(data, "description", "纠错说明", 4000)
    evidence_id = pick(data, "evidenceId", "evidence_id")
    if evidence_id:
        ev = db.get(Evidence, evidence_id)
        if ev is None or not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    expected = pick(data, "expectedVersion", "expected_version")
    if expected is not None and int(expected) != int(event.current_rev):
        raise ApiError(409, "VERSION_CONFLICT", "事件已被更新，请刷新后重试。", currentVersion=event.current_rev)

    def handler():
        review = Review(
            kind="correction",
            title=f"纠错：{event.headline}"[:250],
            source_rev=f"{event.id}-r{event.current_rev}",
            target_rev=None,
            reason=description,
            status="pending",
            before={"eventId": event.id, "rev": event.current_rev, "headline": event.headline, "verification": event.verification},
            after={"eventId": event.id, "kind": kind, "description": description, "evidenceId": evidence_id},
            scope_id=event.scope_id,
            classification=event.classification,
            created_by=user.id,
        )
        db.add(review)
        db.flush()
        for reviewer in reviewers_for_scope(
            db,
            event.scope_id,
            exclude_user_id=user.id,
            classification=event.classification,
            owner_id=event.owner_id,
            object_type="event",
            object_id=event.id,
        ):
            notify_user(
                db, reviewer.id, kind="todo", title=f"待审纠错：{event.headline}"[:500],
                body="有新的纠错提案待复核，请核对证据差异。",
                event_id=event.id, event_revision_id=current_revision(db, event).id if current_revision(db, event) else None,
                dedupe_key=f"review:{review.id}:{reviewer.id}",
                reason={"reviewId": review.id, "kind": "correction"},
            )
        audit_event(
            db, request, user, "event.correction.create", "review", review.id, scope_id=event.scope_id,
            diff={"eventId": event.id, "kind": kind, "sourceRev": review.source_rev},
        )
        db.commit()
        return wrap({"reviewId": review.id, "number": review.id, "id": review.id, "status": "pending", "eventId": event.id, "sourceRev": review.source_rev}, request), 201

    return idempotent(db, user, request, f"event.correction:{event.id}", data, handler)


@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    evidence = db.get(Evidence, evidence_id)
    if evidence is None or not can_read(db, user, scope_id=evidence.scope_id, classification=evidence.classification, object_type="evidence", object_id=evidence.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    data = evidence_dict(db, evidence, include_event_ids=True)
    data["links"] = db.scalars(select(EventEvidence).where(EventEvidence.evidence_id == evidence.id)).all() and [
        {"eventId": link.event_id, "stance": link.stance, "assertion": link.assertion}
        for link in db.scalars(select(EventEvidence).where(EventEvidence.evidence_id == evidence.id)).all()
        if (lambda ev: ev is not None and can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="event", object_id=ev.id))(db.get(Event, link.event_id))
    ]
    return wrap(data, request)


@router.get("/posts")
def list_posts(
    request: Request,
    scopeId: Optional[str] = None,
    sourceId: Optional[str] = None,
    q: Optional[str] = None,
    channel: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 30,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=30)
    if channel and channel not in CONTENT_CHANNELS:
        raise validation_error("channel", "channel 必须是 ai_dev、hardtech、product_business 或 industry。", "invalid")
    cursor_data = decode_cursor(cursor)
    qh = query_hash({"scopeId": scopeId, "sourceId": sourceId, "q": (q or "").lower(), "channel": channel})
    cursor_key = None
    if cursor_data is not None:
        if cursor_data.get("v") != 1 or cursor_data.get("pv") != user.policy_version or cursor_data.get("qh") != qh:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
        cursor_key = (str(cursor_data.get("ts") or ""), str(cursor_data.get("id") or ""))
        if not cursor_key[0]:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
    conditions: List[Any] = [readable_condition(Post, db, user), Post.status == "active"]
    if scopeId:
        conditions.append(Post.scope_id == scopeId)
    if sourceId:
        conditions.append(Post.source_id == sourceId)
    if channel:
        conditions.append(Post.raw["channel"].as_string() == channel)
    needle = (q or "").strip().lower()
    if needle:
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        searchable = func.lower(
            func.coalesce(Post.title, "")
            + " "
            + func.coalesce(Post.summary, "")
            + " "
            + case((Post.content_level != "link_only", Post.content), else_="")
        )
        conditions.append(searchable.like(f"%{escaped}%", escape="\\"))
    published_expr = func.coalesce(Post.published_at, Post.observed_at)
    total = int(db.scalar(select(func.count()).select_from(Post).where(*conditions)) or 0)
    stmt = select(Post).where(*conditions)
    if cursor_key is not None:
        try:
            cursor_dt = parse_dt(cursor_key[0])
        except Exception:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
        if cursor_dt is None:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
        if cursor_dt.tzinfo is None:
            cursor_dt = cursor_dt.replace(tzinfo=timezone.utc)
        stmt = stmt.where(or_(
            published_expr < cursor_dt,
            and_(published_expr == cursor_dt, Post.id < cursor_key[1]),
        ))
    rows = list(db.scalars(
        stmt.order_by(published_expr.desc(), Post.id.desc()).limit(limit_value + 1)
    ).all())
    has_more = len(rows) > limit_value
    page = rows[:limit_value]
    def pkey(post):
        dt = post.published_at or post.observed_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (dt.astimezone(timezone.utc).isoformat(), post.id)
    next_cursor = encode_cursor({"v": 1, "pv": user.policy_version, "qh": qh, "ts": pkey(page[-1])[0], "id": page[-1].id}) if page and has_more else None
    items = [post_dict(db, p) for p in page]
    return wrap({"items": items, "total": total, "nextCursor": next_cursor}, request, next_cursor)


@router.get("/feed")
def get_feed(
    request: Request,
    view: str = "all",
    scopeId: Optional[str] = None,
    sort: str = "latest",
    cursor: Optional[str] = None,
    limit: int = 30,
    q: Optional[str] = None,
    channel: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=30)
    if channel and channel not in CONTENT_CHANNELS:
        raise validation_error("channel", "channel 必须是 ai_dev、hardtech、product_business 或 industry。", "invalid")
    cursor_data = decode_cursor(cursor)
    offset = 0
    if cursor_data is not None:
        if cursor_data.get("v") != 1 or cursor_data.get("pv") != user.policy_version:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效，请重新加载列表。")
        offset = int(cursor_data.get("offset") or 0)
    events_data = _query_events(db, user, scopeId=scopeId, view=view, sort=sort if sort in SORTS else "latest", cursor=None, limit=100, q=q, channel=channel)
    event_items = events_data["items"]
    post_conditions = [readable_condition(Post, db, user), Post.status == "active"]
    if scopeId:
        post_conditions.append(Post.scope_id == scopeId)
    if channel:
        post_conditions.append(Post.raw["channel"].as_string() == channel)
    needle = (q or "").strip().lower()
    if needle:
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        searchable = func.lower(
            func.coalesce(Post.title, "")
            + " "
            + func.coalesce(Post.summary, "")
            + " "
            + case((Post.content_level != "link_only", Post.content), else_="")
        )
        post_conditions.append(searchable.like(f"%{escaped}%", escape="\\"))
    post_count = int(db.scalar(select(func.count()).select_from(Post).where(*post_conditions)) or 0)

    # Never materialize the whole post corpus for a page. The combined feed is ordered as
    # "events first, then posts" (the existing contract), so map the requested offset onto
    # the post segment and fetch only the rows needed for this page.
    event_segment = len(event_items)
    if offset < event_segment:
        page_events = event_items[offset:offset + limit_value]
        remaining = limit_value - len(page_events)
        page_posts = list(
            db.scalars(
                select(Post).where(*post_conditions)
                .order_by(Post.observed_at.desc(), Post.id.desc())
                .limit(remaining)
            ).all()
        ) if remaining > 0 else []
    else:
        page_events = []
        post_offset = offset - event_segment
        page_posts = list(
            db.scalars(
                select(Post).where(*post_conditions)
                .order_by(Post.observed_at.desc(), Post.id.desc())
                .offset(post_offset)
                .limit(limit_value)
            ).all()
        )
    post_items = [post_dict(db, p) for p in page_posts]
    # Events take priority, raw posts follow as the source-news layer. Each item carries `type`
    # so the frontend can switch between event view and original-news view without another API.
    page = (page_events + post_items)
    total = events_data["total"] + post_count
    reachable_total = event_segment + post_count
    next_offset = offset + limit_value
    next_cursor = encode_cursor({"v": 1, "pv": user.policy_version, "offset": next_offset}) if next_offset < reachable_total else None
    return wrap({"items": page, "total": total, "nextCursor": next_cursor, "eventCount": events_data["total"], "postCount": post_count}, request, next_cursor)


@router.get("/home")
def home(
    request: Request,
    view: str = "all",
    scopeId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    now = utcnow()
    cutoff = now - timedelta(hours=24)
    all_events = _query_events(db, user, scopeId=scopeId, view=view, sort="importance", limit=100)["items"]
    recent = []
    for item in all_events:
        ts = parse_dt(item.get("firstPublishedAt")) if item.get("firstPublishedAt") else None
        if ts is not None and ts >= cutoff:
            recent.append(item)
    verified = [i for i in recent if i["verification"] == "verified"]
    top10 = []
    per_subject: Dict[str, int] = {}
    for item in verified:
        key = item.get("subjectEntityId") or item.get("subject") or item["id"]
        if per_subject.get(key, 0) >= 2:
            continue
        per_subject[key] = per_subject.get(key, 0) + 1
        top10.append(item)
        if len(top10) >= 10:
            break
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    tz_name = (pref.timezone if pref and pref.timezone else get_settings().timezone) or "Asia/Shanghai"
    try:
        local_now = now.astimezone(ZoneInfo(tz_name))
    except Exception:
        tz_name = "UTC"
        local_now = now.astimezone(timezone.utc)
    tasks = db.scalars(select(Task).where(readable_condition(Task, db, user))).all()
    open_tasks = [t for t in tasks if t.status in ("open", "in_progress", "blocked") and t.assignee_id == user.id]
    unassigned_role_tasks = []
    if pref is None:
        pref = Preference(user_id=user.id)
    follows = sum(1 for i in all_events if i.get("followed"))
    high_impact = sum(1 for i in all_events if i["score"] >= 75)
    key_changes = "；".join(i["headline"] for i in top10[:3]) or "当前暂无已核实的重点变化。"
    brief_text = f"过去 24 小时共发现 {len(recent)} 条可见事件，其中 {len(verified)} 条已核实。重点变化：{key_changes}"
    conclusions = [{"text": i["headline"], "eventId": i["id"], "score": i["score"]} for i in top10[:3]]
    sources = db.scalars(select(Source).where(readable_condition(Source, db, user))).all()
    degraded = [s for s in sources if s.state == "error" or s.consecutive_failures > 0]
    return wrap({
        "date": local_now.date().isoformat(),
        "timezone": tz_name,
        "brief": {"title": "今日简报", "text": brief_text, "conclusions": conclusions, "generatedBy": "offline-rules"},
        "top10": top10,
        "numbers": {
            "newEvents24h": len(recent),
            "verified24h": len(verified),
            "highImpact": high_impact,
            "followedChanges": follows,
            "openTasks": len(open_tasks),
        },
        "updatedAt": iso(now),
        "degradedSources": [
            {"id": s.id, "name": s.name, "state": s.state, "lastError": s.last_error, "lastOkAt": iso(s.last_ok_at)}
            for s in degraded[:10]
        ],
        "degradedSourceCount": len(degraded),
    }, request)
