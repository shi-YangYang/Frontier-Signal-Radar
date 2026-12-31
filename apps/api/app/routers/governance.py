from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from ..audit import sanitize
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
    current_revision,
    has_review_role,
    notify_user,
    readable_event_by_id,
    reopen_tasks_for_refs,
    resolve_refs,
    reviewers_for_scope,
)
from ..models import (
    AnalysisRun,
    AppSetting,
    AuditLog,
    Backup,
    Channel,
    CollectionItem,
    Comment,
    Delivery,
    Entity,
    Event,
    EventEvidence,
    EventMapping,
    EventRevision,
    Evidence,
    Grant,
    InboxItem,
    Job,
    Membership,
    Profile,
    ProfileRevision,
    Reading,
    Report,
    ReportEdition,
    RestoreDrill,
    Review,
    Scope,
    Source,
    Task,
    TaskHistory,
    User,
    Watch,
)
from ..policy import can_action, can_read, readable_condition, scope_ancestors, user_memberships
from ..security import ApiError, get_current_user, require_global_role
from ..serializers import (
    audit_dict,
    backup_dict,
    drill_dict,
    job_dict,
    job_dict as serialize_job,
    profile_dict,
    review_dict,
    safe_channel_dict,
)
from ..services import ai, backup as backup_service, channel_adapters, model_gateway, runtime_policy, scoring

router = APIRouter()
REVIEW_KINDS = {"merge", "split", "correction", "retraction", "entity", "profile", "report", "other"}
REVIEW_DECISIONS = {"approved", "rejected"}
CHANNEL_KINDS = {"in_app", "webhook", "feishu", "wecom", "dingtalk", "bark", "email"}
POLICY_DEFAULTS = runtime_policy.POLICY_DEFAULTS
ops_dependency = require_global_role("admin", "auditor")


# ---------------------------------------------------------------------------
# Reviews and their domain side effects
# ---------------------------------------------------------------------------


def _extract_event_id(db: DBSession, value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    if db.get(Event, text) is not None:
        return text
    match = re.match(r"^(.+?)(?:-r\d+|@\d+|:r\d+)$", text)
    if match and db.get(Event, match.group(1)) is not None:
        return match.group(1)
    return None


def _recompute_event_score(db: DBSession, event: Event) -> None:
    rows = db.execute(
        select(Evidence, EventEvidence.stance)
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
    ).all()
    docs = []
    for ev, stance in rows:
        docs.append({
            "id": ev.id, "origin_family": ev.origin_family, "status": ev.status, "rights": ev.rights,
            "quote": ev.quote, "locator": ev.locator, "stance": stance,
            "conflict": stance == "dispute" or ev.status != "active",
        })
    e = scoring.score_evidence_quality(docs)
    if event.verification == "disputed":
        e = min(e, 0.4)
    now = utcnow()
    first = event.first_published_at
    if first is None:
        hours = 0.0
    else:
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        hours = max(0.0, (now - first).total_seconds() / 3600.0)
    score, components = scoring.score_importance(
        evidence_quality=e, change_type=event.change_type, novelty=1.0, hours_since_change=hours,
        conflict=event.verification == "disputed",
    )
    event.score = score
    event.score_components = components


def _append_event_revision(
    db: DBSession, event: Event, actor_id: Optional[str], reason: str, *,
    extra_unresolved: Optional[List[Any]] = None, extra_facts: Optional[List[Any]] = None,
) -> EventRevision:
    cur = current_revision(db, event)
    rev_no = int(event.current_rev or 0) + 1
    facts = copy.deepcopy(cur.facts if cur else [])
    unresolved = copy.deepcopy(cur.unresolved if cur else [])
    for fact in extra_facts or []:
        facts.append(fact)
    for item in extra_unresolved or []:
        if item not in unresolved:
            unresolved.append(item)
    revision = EventRevision(
        event_id=event.id, rev=rev_no, headline=event.headline, summary=event.summary,
        facts=facts, unresolved=unresolved, status="active", score=event.score,
        score_components=event.score_components or {}, verification=event.verification,
        change_reason=reason, created_by=actor_id,
    )
    db.add(revision)
    db.flush()
    event.current_rev = rev_no
    db.flush()
    return revision


def _clone_evidence_link(db: DBSession, source_link: EventEvidence, target_event: Event, target_revision: EventRevision, *, stance: Optional[str] = None) -> bool:
    existing = db.scalar(
        select(EventEvidence).where(EventEvidence.event_id == target_event.id, EventEvidence.evidence_id == source_link.evidence_id)
    )
    if existing is not None:
        return False
    db.add(EventEvidence(
        event_id=target_event.id, event_revision_id=target_revision.id, evidence_id=source_link.evidence_id,
        assertion=source_link.assertion, stance=stance or source_link.stance, locator=source_link.locator,
    ))
    return True


def _merge_events(db: DBSession, source: Event, target: Event, review: Review, actor: User) -> dict:
    if source.id == target.id:
        raise ApiError(422, "INVALID_REVIEW", "不能将事件合并到自身。")
    review_reason = review.decision_reason or review.reason
    mapping = EventMapping(
        kind="merge", source_event_id=source.id, target_event_id=target.id, review_id=review.id,
        actor_id=actor.id, reason=review_reason, active=True, meta={"evidenceMoved": 0},
    )
    db.add(mapping)
    db.flush()
    target_revision = _append_event_revision(db, target, actor.id, f"合并事件 {source.id}（审核 {review.id}）")
    moved_evidence = 0
    for link in db.scalars(select(EventEvidence).where(EventEvidence.event_id == source.id)).all():
        if _clone_evidence_link(db, link, target, target_revision):
            moved_evidence += 1
    source.merged_into_id = target.id
    source.status = "merged"
    # Move references to the canonical target event while preserving original delivery keys.
    for delivery in db.scalars(select(Delivery).where(Delivery.event_id == source.id)).all():
        delivery.event_id = target.id
        delivery.event_revision_id = target_revision.id
        delivery.event_rev = target.current_rev
    for item in db.scalars(select(InboxItem).where(InboxItem.event_id == source.id)).all():
        item.event_id = target.id
    for collection_item in db.scalars(select(CollectionItem).where(CollectionItem.event_id == source.id)).all():
        existing = db.scalar(
            select(CollectionItem).where(
                CollectionItem.collection_id == collection_item.collection_id,
                CollectionItem.user_id == collection_item.user_id,
                CollectionItem.event_id == target.id,
            )
        )
        if existing is not None:
            db.delete(collection_item)
        else:
            collection_item.event_id = target.id
    for reading in db.scalars(select(Reading).where(Reading.event_id == source.id)).all():
        existing = db.scalar(select(Reading).where(Reading.user_id == reading.user_id, Reading.event_id == target.id))
        if existing is not None:
            existing.read_rev = max(existing.read_rev or 0, reading.read_rev or 0)
            db.delete(reading)
        else:
            reading.event_id = target.id
    for watch in db.scalars(select(Watch).where(Watch.target_type == "event", Watch.target_id == source.id)).all():
        existing = db.scalar(select(Watch).where(Watch.user_id == watch.user_id, Watch.target_type == "event", Watch.target_id == target.id))
        if existing is not None:
            db.delete(watch)
        else:
            watch.target_id = target.id
    for task in db.scalars(select(Task).where(Task.event_id == source.id)).all():
        task.event_id = target.id
        task.event_revision_id = target_revision.id
    for comment in db.scalars(select(Comment).where(Comment.object_type == "event", Comment.object_id == source.id)).all():
        comment.object_id = target.id
    mapping.meta = {"evidenceMoved": moved_evidence, "targetRev": target.current_rev}
    _recompute_event_score(db, target)
    target_revision.score = target.score
    target_revision.score_components = target.score_components or {}
    db.flush()
    return {"mappingId": mapping.id, "sourceEventId": source.id, "targetEventId": target.id, "targetEventRevision": target.current_rev, "movedEvidence": moved_evidence}


def _split_events(db: DBSession, source: Event, target: Event, review: Review, actor: User, after: dict) -> dict:
    if source.id == target.id and not after.get("detachSource"):
        raise ApiError(422, "INVALID_REVIEW", "拆分目标不能与来源事件相同。")
    review_reason = review.decision_reason or review.reason
    evidence_values = after.get("evidenceIds") if isinstance(after.get("evidenceIds"), list) else None
    if not evidence_values and isinstance(after.get("splitEvidenceIds"), list):
        evidence_values = after.get("splitEvidenceIds")
    evidence_ids = [str(x) for x in (evidence_values or ([after.get("evidenceId")] if after.get("evidenceId") else []))]
    evidence_id = evidence_ids[0] if len(evidence_ids) == 1 else None
    detach_only = bool(source.merged_into_id and source.merged_into_id == target.id and (after.get("detachSource") or not evidence_ids))
    mapping = EventMapping(
        kind="split", source_event_id=source.id, target_event_id=target.id, review_id=review.id,
        actor_id=actor.id, reason=review_reason, active=True,
        meta={"evidenceId": evidence_id, "evidenceIds": evidence_ids, "detachSource": detach_only},
    )
    db.add(mapping)
    db.flush()
    if detach_only:
        source.merged_into_id = None
        source.status = "active"
        _recompute_event_score(db, source)
        db.flush()
        return {"mappingId": mapping.id, "sourceEventId": source.id, "targetEventId": target.id, "detached": True}
    if target.merged_into_id == source.id:
        target.merged_into_id = None
        target.status = "active"
    target_cur = current_revision(db, target)
    if target_cur is None:
        target.headline = target.headline or target.title
        target.summary = target.summary or ""
        target.first_published_at = target.first_published_at or source.first_published_at
        target.verification = target.verification or "pending"
        target.current_rev = 1
        target_cur = EventRevision(
            event_id=target.id, rev=1, headline=target.headline, summary=target.summary, facts=[], unresolved=[],
            status="active", score=target.score, score_components=target.score_components or {},
            verification=target.verification, change_reason="拆分建立", created_by=actor.id,
        )
        db.add(target_cur)
        db.flush()
        target.current_rev = 1
    elif evidence_ids:
        target_cur = _append_event_revision(db, target, actor.id, f"从事件 {source.id} 拆入证据（审核 {review.id}）")
    moved = 0
    for eid in evidence_ids:
        links = db.scalars(select(EventEvidence).where(EventEvidence.event_id == source.id, EventEvidence.evidence_id == eid)).all()
        if not links:
            raise ApiError(422, "EVIDENCE_NOT_IN_EVENT", f"待拆出的证据 {eid} 不属于来源事件。")
        for link in links:
            if _clone_evidence_link(db, link, target, target_cur):
                moved += 1
            db.delete(link)
    if evidence_ids:
        _append_event_revision(db, source, actor.id, f"拆出证据 {', '.join(evidence_ids)}（审核 {review.id}）")
    _recompute_event_score(db, source)
    _recompute_event_score(db, target)
    target_cur.score = target.score
    target_cur.score_components = target.score_components or {}
    db.flush()
    return {"mappingId": mapping.id, "sourceEventId": source.id, "targetEventId": target.id, "movedEvidence": moved, "targetEventRevision": target.current_rev}


def _apply_correction_review(db: DBSession, review: Review, actor: User) -> dict:
    after = review.after or {}
    before = review.before or {}
    event_id = after.get("eventId") or before.get("eventId") or _extract_event_id(db, review.source_rev)
    event = db.get(Event, str(event_id)) if event_id else None
    if event is None:
        raise ApiError(422, "REVIEW_TARGET_MISSING", "纠错关联事件不存在，无法应用。")
    if event.scope_id != review.scope_id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_read(db, actor, scope_id=event.scope_id, classification=event.classification, object_type="event", object_id=event.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    kind = str(after.get("kind") or "other")
    description = str(after.get("description") or review.reason or review.title)
    evidence_id = after.get("evidenceId")
    evidence = db.get(Evidence, str(evidence_id)) if evidence_id else None
    if evidence_id and evidence is None:
        raise ApiError(422, "REVIEW_TARGET_MISSING", "纠错依据证据不存在。")
    if evidence is not None:
        if evidence.scope_id != review.scope_id:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        if not can_read(db, actor, scope_id=evidence.scope_id, classification=evidence.classification, object_type="evidence", object_id=evidence.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    conflict = kind in ("conflict", "fact_error", "retraction")
    if conflict:
        event.verification = "disputed"
    event.status = "active"
    extra_unresolved = [f"纠错复核（{review.id}）：{description}"]
    revision = _append_event_revision(db, event, actor.id, f"纠错已批准：{description[:180]}", extra_unresolved=extra_unresolved)
    if evidence is not None:
        if kind == "retraction":
            evidence.status = "retracted"
        existing = db.scalar(select(EventEvidence).where(EventEvidence.event_id == event.id, EventEvidence.evidence_id == evidence.id))
        stance = "dispute" if kind == "conflict" else "support"
        if existing is None:
            db.add(EventEvidence(
                event_id=event.id, event_revision_id=revision.id, evidence_id=evidence.id,
                assertion=description[:500], stance=stance, locator=evidence.locator,
            ))
        elif kind == "conflict":
            existing.stance = "dispute"
    _recompute_event_score(db, event)
    revision.score = event.score
    revision.score_components = event.score_components or {}
    revision.verification = event.verification
    reopened = reopen_tasks_for_refs(db, [{"type": "event", "id": event.id}], actor.id, "事件纠错已批准，原结论需复核。")
    db.flush()
    return {"eventId": event.id, "eventRevision": event.current_rev, "verification": event.verification, "reopenedTasks": len(reopened), "evidenceRetracted": bool(evidence is not None and kind == "retraction")}


def _apply_profile_review(db: DBSession, review: Review, actor: User, decision: str) -> dict:
    after = review.after or {}
    before = review.before or {}
    profile_id = after.get("profileId") or after.get("profile_id") or before.get("profileId") or before.get("profile_id")
    rev_no = after.get("rev") or before.get("rev") or review.target_rev or review.source_rev
    profile = db.get(Profile, str(profile_id)) if profile_id else None
    if profile is None or rev_no is None:
        return {}
    if profile.scope_id != review.scope_id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_read(
        db,
        actor,
        scope_id=profile.scope_id,
        classification=profile.classification,
        owner_id=profile.owner_id,
        object_type="profile",
        object_id=profile.id,
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    try:
        rev_no_int = int(rev_no)
    except Exception:
        return {}
    rev = db.scalar(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.rev == rev_no_int))
    if rev is None:
        raise ApiError(422, "REVIEW_TARGET_MISSING", "画像修订不存在。")
    if rev.created_by == actor.id:
        raise ApiError(403, "SELF_REVIEW", "不能复核自己创建的画像修订。")
    if rev.status != "draft":
        raise ApiError(409, "REVISION_ALREADY_DECIDED", "画像修订已处理。")
    rev.reviewed_by = actor.id
    rev.review_reason = review.decision_reason or review.reason
    if decision == "approved":
        if rev.expiry is not None:
            exp = rev.expiry.replace(tzinfo=timezone.utc) if rev.expiry.tzinfo is None else rev.expiry
            if exp <= utcnow():
                raise ApiError(409, "PROFILE_EXPIRED", "画像修订已过期，不能生效。")
        for other in db.scalars(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.id != rev.id, ProfileRevision.status == "active")).all():
            other.status = "superseded"
        rev.status = "active"
        profile.status = "active"
        profile.current_revision = rev.rev
        profile.current_revision_id = rev.id
    else:
        rev.status = "rejected"
        if db.scalar(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id, ProfileRevision.status == "active")) is None:
            profile.status = "draft"
    db.flush()
    return {"profileId": profile.id, "profileRev": rev.rev, "profileRevisionStatus": rev.status}


def _apply_report_review(db: DBSession, review: Review, actor: User, decision: str) -> dict:
    after = review.after or {}
    before = review.before or {}
    edition_id = (
        after.get("editionId")
        or after.get("edition_id")
        or after.get("reportEditionId")
        or after.get("report_edition_id")
        or before.get("editionId")
        or before.get("edition_id")
        or before.get("reportEditionId")
        or before.get("report_edition_id")
    )
    edition = db.get(ReportEdition, str(edition_id)) if edition_id else None
    if edition is None:
        report_id = after.get("reportId") or after.get("report_id") or before.get("reportId") or before.get("report_id")
        report = db.get(Report, str(report_id)) if report_id else None
        if report is not None:
            edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    if edition is None:
        return {}
    report = db.get(Report, edition.report_id)
    if report is None:
        return {}
    if report.scope_id != review.scope_id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not can_read(
        db,
        actor,
        scope_id=report.scope_id,
        classification=report.classification,
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    audience_scope = edition.audience_scope_id or report.scope_id
    audience_class = edition.audience_classification or report.classification
    if not can_read(
        db,
        actor,
        scope_id=audience_scope,
        classification=audience_class,
        owner_id=report.owner_id,
        object_type="report",
        object_id=report.id,
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if edition.author_id == actor.id or report.owner_id == actor.id:
        raise ApiError(403, "SELF_REVIEW", "作者不能审批自己的报告。")
    if decision == "approved":
        if edition.status != "in_review":
            raise ApiError(409, "INVALID_STATE", "报告不在待审核状态。")
        edition.approver_id = actor.id
        edition.decision_reason = review.decision_reason or "审核通过"
        edition.version = int(edition.version or 0) + 1
        return {"reportId": report.id, "editionId": edition.id, "approved": True}
    if edition.status != "in_review":
        raise ApiError(409, "INVALID_STATE", "报告不在待审核状态。")
    edition.status = "rejected"
    edition.approver_id = actor.id
    edition.decision_reason = review.decision_reason or review.reason
    edition.version = int(edition.version or 0) + 1
    report.status = "rejected"
    return {"reportId": report.id, "editionId": edition.id, "rejected": True}


_REVIEW_CLASS_RANK = {"internal": 0, "restricted": 1}


def _review_container_value(container: Any, *keys: str) -> Any:
    if not isinstance(container, dict):
        return None
    for key in keys:
        if container.get(key) is not None and container.get(key) != "":
            return container.get(key)
    return None


def _resolve_review_targets(
    db: DBSession,
    user: User,
    *,
    kind: str,
    before: Any,
    after: Any,
    source_rev: Any = None,
    target_rev: Any = None,
    data: Optional[dict] = None,
    expected_scope_id: Optional[str] = None,
    expected_classification: Optional[str] = None,
) -> dict:
    """Resolve and authorize every object referenced by a review proposal.

    Missing or unreadable targets use 404 semantics. Readable targets that span scopes are
    rejected before any Review row is created, and decide_review re-runs this check so a
    later scope move or access revocation cannot redirect an existing proposal.
    """
    data = data if isinstance(data, dict) else {}
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    scopes = set()
    classifications: List[str] = []
    events: Dict[str, Event] = {}
    evidences: Dict[str, Evidence] = {}
    profiles: Dict[str, Profile] = {}
    profile_revisions: List[ProfileRevision] = []
    reports: Dict[str, Report] = {}
    editions: Dict[str, ReportEdition] = {}
    entities: Dict[str, Entity] = {}

    def add_target(obj: Any, object_type: str, bucket: dict, *, owner_id: Optional[str] = None) -> None:
        if obj is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        if not can_read(
            db,
            user,
            scope_id=obj.scope_id,
            classification=obj.classification,
            owner_id=owner_id if owner_id is not None else getattr(obj, "owner_id", None),
            object_type=object_type,
            object_id=obj.id,
        ):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        bucket[obj.id] = obj
        scopes.add(obj.scope_id)
        classifications.append(obj.classification)

    # Events: explicit fields on the proposal plus event ids carried by sourceRev/targetRev.
    for container in (before, after, data):
        for key in ("eventId", "sourceEventId", "targetEventId"):
            value = _review_container_value(container, key)
            if value is not None:
                event_id = _extract_event_id(db, value)
                if event_id is None:
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                add_target(db.get(Event, event_id), "event", events)
    for value in (source_rev, target_rev):
        if value is None or value == "":
            continue
        event_id = _extract_event_id(db, value)
        if event_id is not None:
            add_target(db.get(Event, event_id), "event", events)

    # Evidence ids can be a single field or lists used by split proposals.
    evidence_values: List[str] = []
    for container in (before, after, data):
        single = _review_container_value(container, "evidenceId", "evidence_id")
        if single is not None:
            evidence_values.append(str(single))
        for key in ("evidenceIds", "splitEvidenceIds"):
            values = container.get(key) if isinstance(container, dict) else None
            if isinstance(values, list):
                evidence_values.extend(str(item) for item in values if item)
    for evidence_id in evidence_values:
        add_target(db.get(Evidence, evidence_id), "evidence", evidences)

    # Profile and optional revision reference.
    profile_ids = set()
    for container in (before, after, data):
        value = _review_container_value(container, "profileId", "profile_id")
        if value is not None:
            profile_ids.add(str(value))
    if len(profile_ids) > 1:
        raise validation_error("profileId", "一次审核只能引用一个画像。", "multiple_targets")
    for profile_id in profile_ids:
        add_target(db.get(Profile, profile_id), "profile", profiles)

    revision_values = []
    for container in (before, after):
        value = _review_container_value(container, "rev", "revision")
        if value is not None:
            revision_values.append(str(value).strip())
    if kind == "profile":
        for value in (source_rev, target_rev):
            if value is not None and str(value).strip().isdigit():
                revision_values.append(str(value).strip())
    revision_values = list(dict.fromkeys(revision_values))
    if len(revision_values) > 1:
        raise validation_error("rev", "一次审核只能引用一个画像修订。", "multiple_targets")
    if profiles and revision_values:
        profile = next(iter(profiles.values()))
        try:
            revision_no = int(revision_values[0])
        except (TypeError, ValueError):
            raise validation_error("rev", "画像修订号必须是整数。", "invalid")
        revision = db.scalar(
            select(ProfileRevision).where(
                ProfileRevision.profile_id == profile.id,
                ProfileRevision.rev == revision_no,
            )
        )
        if revision is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        if not can_read(
            db,
            user,
            scope_id=profile.scope_id,
            classification=profile.classification,
            owner_id=profile.owner_id,
            object_type="profile",
            object_id=profile.id,
        ):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        profile_revisions.append(revision)

    # Reports and report editions.
    report_ids = set()
    edition_ids = set()
    for container in (before, after, data):
        report_value = _review_container_value(container, "reportId", "report_id")
        if report_value is not None:
            report_ids.add(str(report_value))
        edition_value = _review_container_value(
            container, "editionId", "edition_id", "reportEditionId", "report_edition_id"
        )
        if edition_value is not None:
            edition_ids.add(str(edition_value))
    if len(report_ids) > 1 or len(edition_ids) > 1:
        raise validation_error("reportId", "一次审核只能引用一个报告版本。", "multiple_targets")
    for edition_id in edition_ids:
        edition = db.get(ReportEdition, edition_id)
        if edition is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        if report_ids and edition.report_id not in report_ids:
            raise validation_error("editionId", "报告版本不属于指定报告。", "target_mismatch")
        report_ids.add(edition.report_id)
        editions[edition.id] = edition
    for report_id in report_ids:
        add_target(db.get(Report, report_id), "report", reports)
    for edition in editions.values():
        report = reports.get(edition.report_id)
        if report is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        audience_scope = edition.audience_scope_id or report.scope_id
        audience_class = edition.audience_classification or report.classification
        if not can_read(
            db,
            user,
            scope_id=audience_scope,
            classification=audience_class,
            owner_id=report.owner_id,
            object_type="report",
            object_id=report.id,
        ):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        classifications.append(audience_class)

    # Optional entity targets for entity review proposals.
    entity_ids = set()
    for container in (before, after, data):
        value = _review_container_value(container, "entityId", "entity_id")
        if value is not None:
            entity_ids.add(str(value))
    if len(entity_ids) > 1:
        raise validation_error("entityId", "一次审核只能引用一个实体。", "multiple_targets")
    for entity_id in entity_ids:
        add_target(db.get(Entity, entity_id), "entity", entities)

    if scopes:
        if len(scopes) > 1:
            raise validation_error("scopeId", "审核范围必须与目标对象范围一致。", "scope_mismatch")
        scope_id = next(iter(scopes))
        requested_scope = _review_container_value(data, "scopeId", "scope_id")
        if requested_scope is not None and str(requested_scope) != scope_id:
            if expected_scope_id is not None:
                raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
            raise validation_error("scopeId", "审核范围必须与目标对象范围一致。", "scope_mismatch")
        target_classification = max(
            classifications or ["internal"], key=lambda item: _REVIEW_CLASS_RANK.get(item, 1)
        )
        requested_classification = _review_container_value(data, "classification")
        if requested_classification is not None:
            requested_classification = str(requested_classification)
            if requested_classification not in _REVIEW_CLASS_RANK:
                raise validation_error("classification", "classification 无效。", "invalid")
            if _REVIEW_CLASS_RANK[requested_classification] < _REVIEW_CLASS_RANK.get(target_classification, 1):
                if expected_classification is not None:
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                raise validation_error("classification", "审核密级不能低于目标对象。", "classification_mismatch")
            classification = requested_classification
        else:
            classification = target_classification
    else:
        requested_scope = _review_container_value(data, "scopeId", "scope_id")
        if not requested_scope:
            company = db.get(Scope, "company")
            requested_scope = company.id if company is not None else None
        if not requested_scope or db.get(Scope, str(requested_scope)) is None:
            raise validation_error("scopeId", "请提供有效的审核范围。", "invalid")
        scope_id = str(requested_scope)
        classification = str(_review_container_value(data, "classification") or "internal")
        if classification not in _REVIEW_CLASS_RANK:
            raise validation_error("classification", "classification 无效。", "invalid")

    if not can_read(db, user, scope_id=scope_id, classification=classification):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if expected_scope_id is not None and scope_id != expected_scope_id:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if expected_classification is not None and _REVIEW_CLASS_RANK.get(classification, 1) > _REVIEW_CLASS_RANK.get(expected_classification, 1):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")

    primary_type = None
    primary_id = None
    primary_owner = None
    for object_type, bucket in (
        ("event", events),
        ("profile", profiles),
        ("report", reports),
        ("evidence", evidences),
        ("entity", entities),
    ):
        if bucket:
            obj = next(iter(bucket.values()))
            primary_type = object_type
            primary_id = obj.id
            primary_owner = getattr(obj, "owner_id", None)
            break

    return {
        "scope_id": scope_id,
        "classification": classification,
        "events": events,
        "evidences": evidences,
        "profiles": profiles,
        "profile_revisions": profile_revisions,
        "reports": reports,
        "editions": editions,
        "entities": entities,
        "primary_type": primary_type,
        "primary_id": primary_id,
        "primary_owner": primary_owner,
    }


@router.post("/reviews")
def create_review(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    kind = str(data.get("kind") or "").strip()
    if kind not in REVIEW_KINDS:
        raise validation_error("kind", "审核类型无效。", "invalid")
    reason = require_text(data, "reason", "审核说明", 4000)
    before = data.get("before") if isinstance(data.get("before"), dict) else {}
    after = data.get("after") if isinstance(data.get("after"), dict) else {}
    before = dict(before)
    after = dict(after)
    source_event_id = pick(data, "sourceEventId", "source_event_id")
    target_event_id = pick(data, "targetEventId", "target_event_id")
    evidence_id = pick(data, "evidenceId", "evidence_id")
    if source_event_id:
        before["sourceEventId"] = str(source_event_id)
        after.setdefault("sourceEventId", str(source_event_id))
    if target_event_id:
        after["targetEventId"] = str(target_event_id)
    if evidence_id:
        after["evidenceId"] = str(evidence_id)
    top_event_id = pick(data, "eventId", "event_id")
    if top_event_id and not (before.get("eventId") or after.get("eventId")):
        after["eventId"] = str(top_event_id)
    source_rev = pick(data, "sourceRev", "source_rev") or before.get("sourceEventId")
    target_rev = pick(data, "targetRev", "target_rev") or after.get("targetEventId")
    targets = _resolve_review_targets(
        db,
        user,
        kind=kind,
        before=before,
        after=after,
        source_rev=source_rev,
        target_rev=target_rev,
        data=data,
    )
    scope_id = targets["scope_id"]
    classification = targets["classification"]
    source_ev = None
    for event in targets["events"].values():
        if source_rev and _extract_event_id(db, source_rev) == event.id:
            source_ev = event
            break
    if source_ev is None and targets["events"]:
        source_ev = next(iter(targets["events"].values()))
    title = optional_text(data, "title", max_len=255)
    if not title:
        if source_ev is not None:
            title = f"{kind} 提案：{source_ev.headline}"[:250]
        else:
            title = f"{kind} 提案：{reason[:120]}"

    def handler():
        review = Review(
            kind=kind, title=title, source_rev=str(source_rev) if source_rev else None,
            target_rev=str(target_rev) if target_rev else None, reason=reason, status="pending",
            before=before, after=after, scope_id=scope_id, classification=classification, created_by=user.id,
        )
        db.add(review)
        db.flush()
        for reviewer in reviewers_for_scope(
            db,
            scope_id,
            exclude_user_id=user.id,
            classification=classification,
            owner_id=targets["primary_owner"],
            object_type=targets["primary_type"],
            object_id=targets["primary_id"],
        ):
            notify_user(
                db, reviewer.id, kind="todo", title=f"待审提案：{title}"[:500],
                body="有新的治理提案待复核。", event_id=source_ev.id if source_ev else None,
                dedupe_key=f"review:{review.id}:{reviewer.id}",
                reason={"reviewId": review.id, "kind": kind},
            )
        audit_event(db, request, user, "review.create", "review", review.id, scope_id=scope_id, diff={"kind": kind, "sourceRev": review.source_rev, "targetRev": review.target_rev})
        db.commit()
        return wrap(review_dict(db, review), request), 201

    return idempotent(db, user, request, "review.create", data, handler)


@router.get("/reviews")
def list_reviews(
    request: Request,
    kind: Optional[str] = None,
    status: Optional[str] = None,
    scopeId: Optional[str] = None,
    limit: int = 100,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    is_admin = "admin" in (user.roles or [])
    memberships = user_memberships(db, user.id)
    has_review_capability = any(m.role in ("reviewer", "team_lead") for m in memberships)
    if not has_review_capability and set(user.roles or []) & {"reviewer", "team_lead"} and memberships:
        has_review_capability = True
    if not has_review_capability:
        now = utcnow()
        for grant in db.scalars(
            select(Grant).where(
                Grant.user_id == user.id,
                Grant.action == "review:decide",
                Grant.effect == "allow",
            )
        ).all():
            until = grant.until
            if until is not None:
                until = until if until.tzinfo is not None else until.replace(tzinfo=now.tzinfo)
                if until <= now:
                    continue
            has_review_capability = True
            break
    if not (is_admin or has_review_capability):
        raise ApiError(403, "FORBIDDEN", "需要审核人或团队负责人权限。")
    limit_value = limit_param(limit, default=100)
    stmt = select(Review).order_by(Review.created_at.desc())
    if kind:
        stmt = stmt.where(Review.kind == kind)
    if status:
        stmt = stmt.where(Review.status == status)
    if scopeId:
        stmt = stmt.where(Review.scope_id == scopeId)
    rows = db.scalars(stmt).all()
    visible = []
    for review in rows:
        if not can_read(
            db,
            user,
            scope_id=review.scope_id,
            classification=review.classification,
            owner_id=review.created_by,
            object_type="review",
            object_id=review.id,
        ):
            continue
        if not is_admin and not has_review_role(
            db,
            user,
            review.scope_id,
            classification=review.classification,
            owner_id=review.created_by,
            object_type="review",
            object_id=review.id,
        ):
            continue
        visible.append(review)
    return wrap({"items": [review_dict(db, r) for r in visible[:limit_value]], "total": len(visible)}, request)


@router.get("/reviews/{review_id}")
def get_review(review_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    review = found_or_404(db.get(Review, review_id))
    is_admin = "admin" in (user.roles or [])
    if not can_read(
        db,
        user,
        scope_id=review.scope_id,
        classification=review.classification,
        owner_id=review.created_by,
        object_type="review",
        object_id=review.id,
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if not (
        is_admin
        or has_review_role(
            db,
            user,
            review.scope_id,
            classification=review.classification,
            owner_id=review.created_by,
            object_type="review",
            object_id=review.id,
        )
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return wrap(review_dict(db, review), request)


@router.post("/reviews/{review_id}/decision")
def decide_review(
    review_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    review = found_or_404(db.get(Review, review_id))
    decision_raw = str(data.get("decision") or "").strip().lower()
    if decision_raw not in REVIEW_DECISIONS:
        raise validation_error("decision", "decision 必须是 approved 或 rejected。", "invalid")
    reason = str(data.get("reason") or "").strip()
    if decision_raw == "rejected" and not reason:
        raise validation_error("reason", "拒绝审核必须填写理由。", "required")
    if not can_read(
        db,
        user,
        scope_id=review.scope_id,
        classification=review.classification,
        owner_id=review.created_by,
        object_type="review",
        object_id=review.id,
    ):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    if review.created_by == user.id:
        raise ApiError(403, "SELF_REVIEW", "不能裁决自己创建的审核提案。")
    if not has_review_role(
        db,
        user,
        review.scope_id,
        classification=review.classification,
        owner_id=review.created_by,
        object_type="review",
        object_id=review.id,
    ):
        raise ApiError(403, "FORBIDDEN", "需要该范围的审核人或团队负责人权限。")
    if review.status != "pending":
        raise ApiError(409, "REVIEW_ALREADY_DECIDED", "该审核已处理，不能重复裁决。")

    def handler():
        _resolve_review_targets(
            db,
            user,
            kind=review.kind,
            before=review.before or {},
            after=review.after or {},
            source_rev=review.source_rev,
            target_rev=review.target_rev,
            data={"scopeId": review.scope_id, "classification": review.classification},
            expected_scope_id=review.scope_id,
            expected_classification=review.classification,
        )
        applied: dict = {}
        after = dict(review.after or {})
        if decision_raw == "approved":
            if review.kind in ("correction", "retraction"):
                applied = _apply_correction_review(db, review, user)
            elif review.kind == "merge":
                source_id = _extract_event_id(db, after.get("sourceEventId") or (review.before or {}).get("sourceEventId") or review.source_rev)
                target_id = _extract_event_id(db, after.get("targetEventId") or review.target_rev)
                source = db.get(Event, source_id) if source_id else None
                target = db.get(Event, target_id) if target_id else None
                if source is None or target is None:
                    raise ApiError(422, "REVIEW_TARGET_MISSING", "合并需要 sourceEventId 与 targetEventId。")
                if source.scope_id != review.scope_id or target.scope_id != review.scope_id:
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                if not can_read(db, user, scope_id=source.scope_id, classification=source.classification, object_type="event", object_id=source.id) or not can_read(db, user, scope_id=target.scope_id, classification=target.classification, object_type="event", object_id=target.id):
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                applied = _merge_events(db, source, target, review, user)
            elif review.kind == "split":
                source_id = _extract_event_id(db, after.get("sourceEventId") or (review.before or {}).get("sourceEventId") or review.source_rev)
                target_id = _extract_event_id(db, after.get("targetEventId") or review.target_rev)
                source = db.get(Event, source_id) if source_id else None
                if source is None:
                    raise ApiError(422, "REVIEW_TARGET_MISSING", "拆分需要来源事件。")
                if source.scope_id != review.scope_id:
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                if not can_read(db, user, scope_id=source.scope_id, classification=source.classification, object_type="event", object_id=source.id):
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                target = db.get(Event, target_id) if target_id else None
                if target is not None and target.scope_id != review.scope_id:
                    raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                if target is None:
                    # A split proposal may carry a newEvent payload (fields for a new event).
                    new_event = after.get("newEvent") if isinstance(after.get("newEvent"), dict) else None
                    if new_event:
                        target = Event(
                            scope_id=source.scope_id, classification=source.classification, owner_id=user.id,
                            subject=str(new_event.get("subject") or source.subject), action=str(new_event.get("action") or source.action),
                            object=new_event.get("object"), subject_entity_id=source.subject_entity_id,
                            title=str(new_event.get("title") or f"拆分：{source.title}")[:500],
                            headline=str(new_event.get("headline") or new_event.get("title") or f"拆分：{source.headline}")[:500],
                            summary=str(new_event.get("summary") or ""), verification="pending", status="active",
                            score=0.0, score_components={}, scoring_version=scoring.SCORING_VERSION,
                            occurred_at=source.occurred_at, effective_at=source.effective_at,
                            first_published_at=source.first_published_at, current_rev=1,
                            change_type=source.change_type, source_kind="split",
                        )
                    elif after.get("evidenceId") or after.get("evidenceIds") or after.get("splitEvidenceIds") or _extract_event_id(db, after.get("evidenceId")):
                        target = Event(
                            scope_id=source.scope_id, classification=source.classification, owner_id=user.id,
                            subject=source.subject, action=source.action, object=source.object,
                            subject_entity_id=source.subject_entity_id, title=f"拆分：{source.title}"[:500],
                            headline=f"拆分：{source.headline}"[:500], summary="", verification="pending", status="active",
                            score=0.0, score_components={}, scoring_version=scoring.SCORING_VERSION,
                            occurred_at=source.occurred_at, effective_at=source.effective_at,
                            first_published_at=source.first_published_at, current_rev=1,
                            change_type=source.change_type, source_kind="split",
                        )
                    else:
                        raise ApiError(422, "REVIEW_TARGET_MISSING", "拆分需要 targetEventId、newEvent、evidenceId 或 evidenceIds。")
                    db.add(target)
                    db.flush()
                    if target.id == source.id:
                        raise ApiError(422, "INVALID_REVIEW", "拆分目标不能与来源事件相同。")
                    if not can_read(db, user, scope_id=target.scope_id, classification=target.classification, object_type="event", object_id=target.id):
                        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
                    after["targetEventId"] = target.id
                applied = _split_events(db, source, target, review, user, after)
            elif review.kind == "profile":
                applied = _apply_profile_review(db, review, user, "approved")
            elif review.kind == "report":
                applied = _apply_report_review(db, review, user, "approved")
            else:
                applied = {"recorded": True}
        else:
            if review.kind == "profile":
                applied = _apply_profile_review(db, review, user, "rejected")
            elif review.kind == "report":
                applied = _apply_report_review(db, review, user, "rejected")
            else:
                applied = {"recorded": True}
        review.status = decision_raw
        review.reviewer_id = user.id
        review.decision_reason = reason or "已审核通过"
        review.decided_at = utcnow()
        if applied:
            after["applied"] = applied
            review.after = after
        creator = db.get(User, review.created_by) if review.created_by else None
        if creator is not None and can_read(
            db,
            creator,
            scope_id=review.scope_id,
            classification=review.classification,
            owner_id=review.created_by,
            object_type="review",
            object_id=review.id,
        ):
            notify_user(
                db, review.created_by, kind="update" if decision_raw == "approved" else "todo",
                title=f"审核{('通过' if decision_raw == 'approved' else '被拒绝')}：{review.title}"[:500],
                body=(reason or ("审核已通过。" if decision_raw == "approved" else "审核被拒绝。"))[:500],
                dedupe_key=f"review-decision:{review.id}:{review.created_by}",
                reason={"reviewId": review.id, "decision": decision_raw, "objectType": review.kind, "objectId": review.source_rev or review.id},
            )
        audit_event(
            db, request, user, "review.decision", "review", review.id, scope_id=review.scope_id,
            diff={"kind": review.kind, "decision": decision_raw, "applied": applied},
        )
        db.commit()
        out = review_dict(db, review)
        out["applied"] = applied
        out["decision"] = decision_raw
        return wrap(out, request), 200

    return idempotent(db, user, request, f"review.decision:{review.id}", data, handler)


# ---------------------------------------------------------------------------
# Admin policies, channels and models
# ---------------------------------------------------------------------------


def _policy_items(db: DBSession) -> dict:
    return runtime_policy.policy_settings(db)


def _policy_payload(db: DBSession) -> dict:
    settings = _policy_items(db)
    rows = db.scalars(
        select(AppSetting)
        .where(AppSetting.key.in_(list(runtime_policy.POLICY_DEFAULTS)))
        .order_by(AppSetting.key.asc())
    ).all()
    items = [
        {
            "key": row.key,
            "value": sanitize(settings.get(row.key, row.value)),
            "updatedBy": row.updated_by,
            "updatedAt": iso(row.updated_at),
        }
        for row in rows
    ]
    return {"items": items, "settings": settings, "effective": runtime_policy.get_effective_policies(db)}


def _normalize_policy_update(key: str, value: Any, current: dict) -> Any:
    if key in runtime_policy.POLICY_DEFAULTS:
        if not isinstance(value, dict):
            raise validation_error(key, "策略值必须是对象。", "type_error")
        if key == "features" and (
            "allowPublicRegistration" in value or "allow_public_registration" in value
        ):
            raise validation_error(
                "allowPublicRegistration",
                "产品不支持公开注册，该开关已移除。",
                "unsupported",
            )
        try:
            return runtime_policy.normalize_section(key, value, current, strict=True)
        except ValueError as exc:
            raise validation_error(key, f"{key} 配置无效：{exc}", "invalid")
    stored = value if isinstance(value, dict) else {"value": value}
    return sanitize(stored)


def _mask_ref(ref: Optional[str]) -> Optional[str]:
    if not ref:
        return None
    tail = ref[-4:] if len(ref) > 4 else ""
    return ("****" + tail) if tail else "****"


_CHANNEL_SECRET_KEY_PARTS = (
    "secret", "token", "password", "passwd", "passphrase", "webhook", "authorization",
    "cookie", "apikey", "api_key", "credential", "private_key", "bearer", "auth_header",
)


def _channel_value_is_sensitive(value: str) -> bool:
    text = value.strip()
    return "://" in text or text.lower().startswith(("env:", "dsh:", "file:"))


def _redact_channel_config(value: Any, depth: int = 0) -> Any:
    """Recursively redact webhook URLs, credential references and secret-like keys."""
    if depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, item in value.items():
            low = str(key).lower()
            if (
                low.endswith("ref")
                or low in ("pass", "pwd")
                or low.endswith("pass")
                or any(part in low for part in _CHANNEL_SECRET_KEY_PARTS)
            ):
                out[key] = "[redacted]"
            elif isinstance(item, str) and _channel_value_is_sensitive(item):
                out[key] = "[redacted]"
            else:
                out[key] = _redact_channel_config(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_redact_channel_config(item, depth + 1) for item in list(value)[:50]]
    if isinstance(value, str) and _channel_value_is_sensitive(value):
        return "[redacted]"
    return value


def _public_channel(channel: Channel) -> dict:
    """Keep the existing public channel fields while redacting config at every depth."""
    out = safe_channel_dict(channel)
    out["config"] = _redact_channel_config(channel.config if isinstance(channel.config, dict) else {})
    return out


def _configured_models(db: DBSession) -> tuple:
    setting = db.scalar(select(AppSetting).where(AppSetting.key == "models"))
    items = []
    if setting is not None and isinstance(setting.value, dict):
        items = list(setting.value.get("items") or [])
    default_id = setting.value.get("defaultId") if setting is not None and isinstance(setting.value, dict) else None
    return items, default_id


def _public_model(item: dict, default_id: Optional[str] = None) -> dict:
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "provider": item.get("provider"),
        "baseUrl": item.get("baseUrl"),
        "modelName": item.get("modelName"),
        "apiKeyRefMasked": _mask_ref(item.get("apiKeyRef")),
        "hasApiKeyRef": bool(item.get("apiKeyRef")),
        "enabled": bool(item.get("enabled", True)),
        "isDefault": bool(default_id and item.get("id") == default_id),
        "status": "configured" if item.get("enabled", True) else "disabled",
    }


def _model_status(db: DBSession) -> dict:
    settings = get_settings()
    items, default_id = _configured_models(db)
    effective = model_gateway.resolve_model_config(db)
    runtime_model = effective["model"] if effective.get("enabled") else "offline-rules"
    configured = bool(settings.model_enabled) or bool([i for i in items if i.get("enabled", True)])
    degraded = not bool(effective.get("enabled"))
    if not configured:
        reason = "模型未配置，使用离线规则检索与摘要；关键词检索与人工报告仍可用。"
    else:
        reason = effective.get("reason") or "外部模型执行器已启用；问答输出经服务端引文与数字一致性校验。"
    return {
        "configured": configured, "degraded": degraded, "degradedReason": reason if degraded else None,
        "currentModel": effective.get("model") or "offline-rules", "runtimeModel": runtime_model,
        "modelName": effective.get("model") or settings.model_name,
        "provider": effective.get("provider") or settings.model_provider,
        "baseUrl": effective.get("base_url") or settings.model_base_url,
        "apiKeyRefMasked": _mask_ref(effective.get("api_key_ref")),
        "modelEnabled": bool(effective.get("enabled")),
        "effective": {"provider": effective.get("provider"), "model": effective.get("model"), "source": effective.get("source"), "keyAvailable": bool(effective.get("enabled"))},
        "note": reason,
    }


@router.get("/admin/policies")
def get_policies(request: Request, user=Depends(require_global_role("admin")), db: DBSession = Depends(get_db)):
    return wrap(_policy_payload(db), request)


@router.patch("/admin/policies")
def patch_policies(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    updates: Dict[str, Any] = {}
    if "settings" in data and isinstance(data["settings"], dict):
        updates = dict(data["settings"])
    elif "key" in data:
        if "value" not in data:
            raise validation_error("value", "缺少配置值。", "required")
        key = str(data["key"])
        if key == "modelBudget":
            key = "model_budget"
        updates = {key: data["value"]}
    else:
        updates = {k: v for k, v in data.items() if k not in ("reason",)}
    if not updates:
        raise validation_error("body", "没有可更新的配置。", "empty")

    def handler():
        changed = []
        now = utcnow()
        before_settings = _policy_items(db)
        after_values: Dict[str, Any] = {}
        for key, value in updates.items():
            key = str(key)
            if key == "modelBudget":
                key = "model_budget"
            if not re.match(r"^[a-z][a-z0-9_]{1,60}$", key):
                raise validation_error("settings", f"配置键无效：{key}", "invalid")
            stored = _normalize_policy_update(key, value, before_settings.get(key, {}))
            row = db.scalar(select(AppSetting).where(AppSetting.key == key))
            if row is None:
                row = AppSetting(key=key, value=stored, updated_by=user.id)
                db.add(row)
            else:
                row.value = stored
                row.updated_by = user.id
                row.updated_at = now
            changed.append(key)
            after_values[key] = stored
        audit_diff: Dict[str, Any] = {"keys": changed}
        for key in changed:
            if key in runtime_policy.POLICY_DEFAULTS:
                audit_diff[key] = {"before": before_settings.get(key, {}), "after": after_values.get(key, {})}
        audit_event(
            db,
            request,
            user,
            "admin.policies.update",
            "app_setting",
            ",".join(changed)[:64],
            diff=sanitize(audit_diff),
        )
        db.commit()
        return wrap({"updated": changed, **_policy_payload(db)}, request), 200

    return idempotent(db, user, request, "admin.policies.update", data, handler)


@router.get("/admin/channels")
def list_channels(request: Request, user=Depends(require_global_role("admin")), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(Channel).order_by(Channel.created_at.asc())).all()
    return wrap({"items": [_public_channel(c) for c in rows], "total": len(rows)}, request)


@router.post("/admin/channels")
def create_channel(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    kind = str(data.get("kind") or "").strip()
    if kind not in CHANNEL_KINDS:
        raise validation_error("kind", "不支持的渠道类型。", "invalid")
    name = require_text(data, "name", "渠道名称", 120)
    scope_id = pick(data, "scopeId", "scope_id") or "company"
    if db.get(Scope, scope_id) is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    config = data.get("config") or {}
    if not isinstance(config, dict):
        raise validation_error("config", "config 必须是对象。", "type_error")
    # External channels are always created disabled and unapproved.
    is_external = kind != "in_app"
    enabled = False if is_external else parse_bool(data.get("enabled"), True)
    approved = False if is_external else parse_bool(data.get("approved"), True)
    credential_ref = data.get("credentialRef") or data.get("credential_ref")

    def handler():
        channel = Channel(
            kind=kind, name=name, scope_id=scope_id, config_ref=data.get("configRef") or data.get("config_ref"),
            credential_ref=str(credential_ref) if credential_ref else None, enabled=enabled, approved=approved,
            config=config,
        )
        db.add(channel)
        db.flush()
        audit_event(db, request, user, "admin.channel.create", "channel", channel.id, scope_id=scope_id, diff={"kind": kind, "enabled": enabled, "approved": approved, "external": is_external})
        db.commit()
        out = _public_channel(channel)
        if is_external:
            out["note"] = "外部渠道默认未启用且未审批，不会执行真实外发。"
        return wrap(out, request), 201

    return idempotent(db, user, request, "admin.channel.create", data, handler)


@router.patch("/admin/channels/{channel_id}")
def update_channel(
    channel_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    channel = found_or_404(db.get(Channel, channel_id))
    data = body_dict(payload)
    if not data:
        raise validation_error("body", "没有可更新的字段。", "empty")
    before = {"name": channel.name, "enabled": channel.enabled, "approved": channel.approved}

    def handler():
        changed = []
        if "name" in data:
            channel.name = require_text(data, "name", "渠道名称", 120)
            changed.append("name")
        if "enabled" in data:
            new_enabled = parse_bool(data.get("enabled"), channel.enabled)
            if channel.kind != "in_app" and new_enabled and not channel.approved:
                raise ApiError(409, "CHANNEL_NOT_APPROVED", "外部渠道必须先审批后才能启用。")
            channel.enabled = new_enabled
            changed.append("enabled")
        if "approved" in data:
            if channel.kind == "in_app":
                raise validation_error("approved", "站内渠道无需审批。", "invalid")
            new_approved = parse_bool(data.get("approved"), channel.approved)
            channel.approved = new_approved
            if not new_approved:
                channel.enabled = False
            changed.append("approved")
        if "config" in data:
            config = data.get("config")
            if not isinstance(config, dict):
                raise validation_error("config", "config 必须是对象。", "type_error")
            channel.config = config
            changed.append("config")
        if "credentialRef" in data or "credential_ref" in data:
            ref = pick(data, "credentialRef", "credential_ref")
            if ref is not None and not isinstance(ref, str):
                raise validation_error("credentialRef", "credentialRef 必须是字符串。", "type_error")
            channel.credential_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
            changed.append("credentialRef")
        if "configRef" in data or "config_ref" in data:
            ref = pick(data, "configRef", "config_ref")
            if ref is not None and not isinstance(ref, str):
                raise validation_error("configRef", "configRef 必须是字符串。", "type_error")
            channel.config_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
            changed.append("configRef")
        if not changed:
            raise validation_error("body", "没有可更新的字段。", "empty")
        channel.updated_at = utcnow()
        audit_event(
            db, request, user, "admin.channel.update", "channel", channel.id, scope_id=channel.scope_id,
            diff={
                "changed": changed, "before": before,
                "after": {"name": channel.name, "enabled": channel.enabled, "approved": channel.approved},
                "kind": channel.kind,
            },
        )
        db.commit()
        return wrap(_public_channel(channel), request), 200

    return idempotent(db, user, request, "admin.channel.update", data, handler)


@router.post("/admin/channels/{channel_id}/test")
def test_channel(
    channel_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    channel = found_or_404(db.get(Channel, channel_id))
    now = utcnow()
    if channel.kind == "in_app":
        receipt = {"state": "delivered", "mock": True, "channel": "in_app", "channelName": channel.name, "testedAt": now.isoformat()}
        audit_event(db, request, user, "admin.channel.test", "channel", channel.id, scope_id=channel.scope_id, diff={"kind": channel.kind, "mock": True, "noExternalRequest": True})
        db.commit()
        return wrap({"channelId": channel.id, "kind": channel.kind, "receipt": receipt, "testedAt": now.isoformat(), "mock": True, "noExternalRequest": True}, request)

    if not channel.approved or not channel.enabled:
        raise ApiError(403, "CHANNEL_NOT_APPROVED", "外部渠道未启用或未审批，未执行外发测试。")
    delivery_status = runtime_policy.external_delivery_status(db)
    if not delivery_status["enabled"]:
        if not delivery_status["envEnabled"] and not delivery_status["policyEnabled"]:
            reason = "部署配置与运行时策略均未开启"
        elif not delivery_status["envEnabled"]:
            reason = "部署配置 FSR_EXTERNAL_DELIVERY_ENABLED 未开启"
        else:
            reason = "运行时策略 externalDeliveryEnabled 未开启"
        raise ApiError(
            503,
            "EXTERNAL_DELIVERY_DISABLED",
            f"外部投递未生效（{reason}），未执行外发测试。",
            policyEnabled=delivery_status["policyEnabled"],
            envEnabled=delivery_status["envEnabled"],
        )

    test_message = {
        "title": f"渠道测试：{channel.name}"[:300],
        "text": "这是一条来自 Frontier Signal Radar 的渠道连通性测试消息。",
        "author": getattr(user, "display_name", "") or "",
        "source": "Frontier Signal Radar",
        "postedAt": now.isoformat(),
        "kind": "test",
        "test": True,
    }
    result = channel_adapters.send_external_channel(channel, test_message, db=db)
    tested_at = utcnow().isoformat()
    result_payload = result.to_dict()
    receipt_payload = dict(result.receipt or {})
    receipt_payload["state"] = result.status
    result_payload["receipt"] = dict(receipt_payload)
    safe_diff = {
        "kind": channel.kind,
        "status": result.status,
        "providerCode": result.provider_code,
        "httpStatus": result.http_status,
        "retryable": bool(result.retryable),
        "mock": False,
        "noExternalRequest": False,
        "test": True,
    }
    audit_event(
        db, request, user, "admin.channel.test", "channel", channel.id, scope_id=channel.scope_id,
        diff=safe_diff, result="ok" if result.status == "delivered" else "failed",
    )
    db.commit()

    if result.status == "delivered":
        return wrap({
            "channelId": channel.id,
            "kind": channel.kind,
            "status": result.status,
            "providerCode": result.provider_code,
            "providerMessage": result.provider_message,
            "retryable": bool(result.retryable),
            "httpStatus": result.http_status,
            "receipt": receipt_payload,
            "testedAt": tested_at,
            "mock": False,
            "noExternalRequest": False,
            "test": True,
        }, request)

    if result.receipt.get("configError"):
        if result.receipt.get("legacyPlaceholder"):
            # Backwards-compatible contract for the seeded placeholder channel
            # (chn-external-sample): it has no real endpoint and is reported as
            # "adapter not configured", never as a successful test.
            raise ApiError(
                503,
                "EXTERNAL_ADAPTER_NOT_CONFIGURED",
                "尚未配置真实外部发送适配器（缺少 Webhook 地址或凭据），未发起外发测试。",
            )
        detail = result.provider_message or "渠道配置不完整或无效。"
        raise ApiError(
            422,
            "CHANNEL_CONFIG_INVALID",
            f"渠道配置无效：{detail}",
            [{"field": "config", "message": detail, "code": result.provider_code}],
        )
    if result.status == "retry_wait":
        raise ApiError(
            503,
            "CHANNEL_TEST_RETRY_WAIT",
            f"渠道测试遇到暂时性失败：{result.provider_message or '稍后重试。'}",
            retryable=True,
            result=result_payload,
        )
    if result.status == "unknown":
        raise ApiError(
            504,
            "CHANNEL_TEST_RESULT_UNKNOWN",
            "渠道测试结果未知，请先核对渠道回执，不要盲目重发。",
            retryable=False,
            result=result_payload,
        )
    raise ApiError(
        502,
        "CHANNEL_TEST_FAILED",
        f"渠道测试发送失败：{result.provider_message or '渠道未确认接收。'}",
        retryable=bool(result.retryable),
        result=result_payload,
    )


@router.get("/admin/models")
def list_models(request: Request, user=Depends(require_global_role("admin")), db: DBSession = Depends(get_db)):
    status = _model_status(db)
    items, default_id = _configured_models(db)
    public = [{
        "id": "offline-rules", "name": "离线规则引擎", "provider": "local", "baseUrl": None,
        "modelName": "offline-rules", "apiKeyRefMasked": None, "hasApiKeyRef": False,
        "enabled": True, "isDefault": not items and not status["configured"], "status": "builtin",
    }]
    public.extend(_public_model(item, default_id) for item in items)
    return wrap({**status, "models": public, "budget": ai.budget_status(db)}, request)


@router.post("/admin/models")
def configure_model(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    if data.get("apiKey") or data.get("api_key"):
        raise ApiError(
            422, "PLAINTEXT_SECRET_REJECTED",
            "仅接受凭据引用（apiKeyRef），不接受明文密钥。",
            [{"field": "apiKey", "message": "不要提交明文密钥，请填写凭据引用名。", "code": "forbidden_field"}],
        )
    name = require_text(data, "name", "模型名称", 120)
    provider = require_text(data, "provider", "提供方", 80)
    model_name = require_text(data, "modelName", "模型标识", 160) if "modelName" in data else require_text(data, "model_name", "模型标识", 160)
    api_key_ref = pick(data, "apiKeyRef", "api_key_ref")
    if not api_key_ref:
        raise validation_error("apiKeyRef", "必须提供凭据引用名（不要提供明文密钥）。", "required")
    base_url = optional_text(data, "baseUrl", "base_url", max_len=500)
    if base_url and not re.match(r"^https?://", base_url):
        raise validation_error("baseUrl", "baseUrl 必须是 http/https 地址。", "format")
    enabled = parse_bool(data.get("enabled"), True)
    make_default = parse_bool(pick(data, "makeDefault", "make_default", "isDefault"), False)

    def handler():
        setting = db.scalar(select(AppSetting).where(AppSetting.key == "models"))
        config = dict(setting.value) if setting is not None and isinstance(setting.value, dict) else {"items": [], "defaultId": None}
        items = list(config.get("items") or [])
        item = {
            "id": new_id("mdl"), "name": name, "provider": provider, "baseUrl": base_url,
            "modelName": model_name, "apiKeyRef": str(api_key_ref), "enabled": enabled,
            "createdBy": user.id, "createdAt": utcnow().isoformat(),
        }
        items.append(item)
        config["items"] = items
        if make_default or not config.get("defaultId"):
            config["defaultId"] = item["id"]
        if setting is None:
            setting = AppSetting(key="models", value=config, updated_by=user.id)
            db.add(setting)
        else:
            setting.value = config
            setting.updated_by = user.id
        audit_event(db, request, user, "admin.model.configure", "app_setting", "models", diff={"modelId": item["id"], "provider": provider, "modelName": model_name, "apiKeyRefMasked": _mask_ref(str(api_key_ref)), "enabled": enabled, "makeDefault": make_default})
        db.commit()
        status = _model_status(db)
        model_public = _public_model(item, config.get("defaultId"))
        return wrap({**status, **model_public, "model": model_public, "configuration": status, "models": [_public_model(i, config.get("defaultId")) for i in items], "budget": ai.budget_status(db)}, request), 201

    return idempotent(db, user, request, "admin.model.configure", data, handler)


# ---------------------------------------------------------------------------
# Ops, audit, usage, jobs, backups
# ---------------------------------------------------------------------------


@router.get("/ops/health")
def ops_health(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    from sqlalchemy import text

    settings = get_settings()
    checks: Dict[str, Any] = {}
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = {"status": "ok", "kind": settings.database_kind}
    except Exception:
        db_ok = False
        checks["database"] = {"status": "error", "kind": settings.database_kind}
    redis_status = "not_configured"
    if settings.redis_url:
        try:
            import redis

            client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.25, socket_timeout=0.25)
            client.ping()
            redis_status = "ok"
        except Exception:
            redis_status = "unavailable"
    checks["redis"] = {"status": redis_status}
    queue_counts = {}
    for status_value in ("queued", "running", "succeeded", "failed", "cancelled"):
        queue_counts[status_value] = int(db.scalar(select(func.count(Job.id)).where(Job.status == status_value)) or 0)
    checks["queue"] = {"status": redis_status if redis_status != "not_configured" else "database_only", "counts": queue_counts, "note": "任务账本在数据库；Redis 未配置时仅保留数据库任务。" if redis_status == "not_configured" else None}
    model_status = _model_status(db)
    checks["model"] = model_status
    latest_backup = db.scalar(select(Backup).order_by(Backup.created_at.desc()).limit(1))
    checks["backup"] = {"status": "ok" if latest_backup else "not_available", "latestAt": iso(latest_backup.created_at) if latest_backup else None}
    sources = db.scalars(select(Source)).all()
    source_gaps = [s for s in sources if s.state == "error" or s.consecutive_failures > 0]
    failures = db.scalars(select(Job).where(Job.status == "failed").order_by(Job.updated_at.desc()).limit(5)).all()
    errors = [
        {"type": "job", "id": j.id, "kind": j.kind, "error": (j.error or "")[:200], "at": iso(j.updated_at)}
        for j in failures
    ]
    degraded_reasons = []
    if redis_status != "ok":
        degraded_reasons.append("Redis 未配置或不可用" if redis_status == "not_configured" else "Redis 不可用")
    if not model_status["configured"]:
        degraded_reasons.append("模型未配置，智能分析使用离线规则降级")
    if not latest_backup:
        degraded_reasons.append("尚无备份记录")
    if source_gaps:
        degraded_reasons.append(f"{len(source_gaps)} 个来源处于异常/失败状态")
    status_value = "ok" if db_ok and not degraded_reasons else ("error" if not db_ok else "degraded")
    data = {
        "status": status_value,
        "checks": checks,
        "jobs": queue_counts,
        "sources": {"total": len(sources), "active": sum(1 for s in sources if s.state == "active"), "paused": sum(1 for s in sources if s.state == "paused"), "error": sum(1 for s in sources if s.state == "error"), "gaps": [{"id": s.id, "name": s.name, "state": s.state, "lastError": s.last_error, "lastOkAt": iso(s.last_ok_at)} for s in source_gaps[:10]], "gapCount": len(source_gaps)},
        "errors": errors,
        "degradedReasons": degraded_reasons,
        "latestBackup": backup_dict(latest_backup) if latest_backup else None,
        "checkedAt": iso(utcnow()),
    }
    return wrap(data, request)


@router.get("/audit")
def list_audit(
    request: Request,
    action: Optional[str] = None,
    object_type: Optional[str] = None,
    objectType: Optional[str] = None,
    actorId: Optional[str] = None,
    dateFrom: Optional[str] = None,
    dateTo: Optional[str] = None,
    limit: int = 100,
    cursor: Optional[str] = None,
    user=Depends(ops_dependency),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=100)
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    if action:
        stmt = stmt.where(AuditLog.action == action)
    obj_type = object_type or objectType
    if obj_type:
        stmt = stmt.where(AuditLog.object_type == obj_type)
    if actorId:
        stmt = stmt.where(AuditLog.actor_id == actorId)
    from_dt = parse_dt(request.query_params.get("from") or dateFrom, "from")
    to_dt = parse_dt(request.query_params.get("to") or dateTo, "to")
    if from_dt:
        stmt = stmt.where(AuditLog.created_at >= from_dt)
    if to_dt:
        stmt = stmt.where(AuditLog.created_at <= to_dt)
    rows = list(db.scalars(stmt).all())
    offset = 0
    cursor_data = decode_cursor(cursor)
    if cursor_data is not None:
        if cursor_data.get("v") != 1:
            raise ApiError(410, "CURSOR_EXPIRED", "分页游标已失效。")
        offset = int(cursor_data.get("offset") or 0)
    total = len(rows)
    page = rows[offset:offset + limit_value]
    next_cursor = encode_cursor({"v": 1, "offset": offset + limit_value}) if offset + limit_value < total else None
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_([r.actor_id for r in page if r.actor_id]))).all()}
    items = []
    for row in page:
        item = audit_dict(row, sanitize_fn=sanitize)
        actor = actors.get(row.actor_id)
        item["actorEmail"] = actor.email if actor else None
        item["actorDisplayName"] = actor.display_name if actor else None
        items.append(item)
    return wrap({"items": items, "total": total, "nextCursor": next_cursor}, request, next_cursor)


@router.get("/usage")
def get_usage(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    budget = ai.budget_status(db)
    runs = db.scalars(select(AnalysisRun)).all()
    total_cost = round(sum(float(r.cost_usd or 0) for r in runs), 6)
    total_in = sum(int(r.tokens_in or 0) for r in runs)
    total_out = sum(int(r.tokens_out or 0) for r in runs)
    by_task: Dict[str, dict] = {}
    for run in runs:
        entry = by_task.setdefault(run.task, {"task": run.task, "calls": 0, "tokensIn": 0, "tokensOut": 0, "costUsd": 0.0})
        entry["calls"] += 1
        entry["tokensIn"] += int(run.tokens_in or 0)
        entry["tokensOut"] += int(run.tokens_out or 0)
        entry["costUsd"] = round(entry["costUsd"] + float(run.cost_usd or 0), 6)
    team_scopes = db.scalars(select(Scope).where(Scope.kind == "team").order_by(Scope.created_at.asc())).all()
    all_scopes = {s.id: s for s in db.scalars(select(Scope)).all()}
    teams = []
    for team in team_scopes:
        member_ids = set()
        for membership in db.scalars(select(Membership).where(Membership.scope_id == team.id)).all():
            user_row = db.get(User, membership.user_id)
            if user_row is not None and user_row.status == "active":
                member_ids.add(user_row.id)
        member_count = len(member_ids)
        if member_count < 5:
            teams.append({"scopeId": team.id, "name": team.name, "memberCount": member_count, "hidden": True, "usage": None, "message": "团队少于 5 人，使用统计已隐藏。"})
            continue
        # Descendant scopes (excluding personal) belong to the team's aggregate bucket.
        descendant_ids = {team.id}
        changed = True
        while changed:
            changed = False
            for sid, scope in all_scopes.items():
                if scope.parent_id in descendant_ids and scope.kind not in ("personal",) and sid not in descendant_ids:
                    descendant_ids.add(sid)
                    changed = True
        team_runs = [r for r in runs if r.scope_id in descendant_ids]
        teams.append({
            "scopeId": team.id, "name": team.name, "memberCount": member_count, "hidden": False, "usage": {
                "calls": len(team_runs), "tokensIn": sum(int(r.tokens_in or 0) for r in team_runs),
                "tokensOut": sum(int(r.tokens_out or 0) for r in team_runs),
                "costUsd": round(sum(float(r.cost_usd or 0) for r in team_runs), 6),
            },
        })
    return wrap({
        "budgetStatus": budget,
        "totals": {"calls": len(runs), "tokensIn": total_in, "tokensOut": total_out, "costUsd": total_cost},
        "byTask": sorted(by_task.values(), key=lambda x: x["costUsd"], reverse=True),
        "teams": teams,
        "hiddenRule": "团队成员少于 5 人时隐藏该团队使用统计；仅按团队聚合，不提供员工阅读排名。",
        "usageByTeam": teams,
    }, request)


@router.get("/jobs")
def list_jobs(
    request: Request,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 100,
    user=Depends(ops_dependency),
    db: DBSession = Depends(get_db),
):
    limit_value = limit_param(limit, default=100)
    stmt = select(Job).order_by(Job.created_at.desc())
    if status:
        stmt = stmt.where(Job.status == status)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    rows = db.scalars(stmt.limit(limit_value)).all()
    return wrap({"items": [job_dict(j) for j in rows], "total": len(rows)}, request)


@router.get("/ops/metrics")
def ops_metrics(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    from ..models import Post

    counts = {}
    for name, model in (("users", User), ("scopes", Scope), ("sources", Source)):
        counts[name] = int(db.scalar(select(func.count()).select_from(model)) or 0)
    counts["posts"] = int(db.scalar(select(func.count(Post.id))) or 0)
    counts["events"] = int(db.scalar(select(func.count(Event.id))) or 0)
    counts["evidence"] = int(db.scalar(select(func.count(Evidence.id))) or 0)
    counts["openTasks"] = int(db.scalar(select(func.count(Task.id)).where(Task.status.in_(["open", "in_progress", "blocked"]))) or 0)
    counts["reports"] = int(db.scalar(select(func.count(Report.id))) or 0)
    counts["publishedReports"] = int(db.scalar(select(func.count(Report.id)).where(Report.status == "published")) or 0)
    counts["reviewsPending"] = int(db.scalar(select(func.count(Review.id)).where(Review.status == "pending")) or 0)
    counts["auditLogs"] = int(db.scalar(select(func.count(AuditLog.id))) or 0)
    deliveries = {}
    for state in ("pending", "scheduled", "delivered", "failed", "unknown", "dead", "cancelled", "retry_wait"):
        deliveries[state] = int(db.scalar(select(func.count(Delivery.id)).where(Delivery.state == state)) or 0)
    return wrap({
        "counts": counts,
        "deliveriesByState": deliveries,
        "jobsByState": {status_value: int(db.scalar(select(func.count(Job.id)).where(Job.status == status_value)) or 0) for status_value in ("queued", "running", "succeeded", "failed", "cancelled")},
        "budgetStatus": ai.budget_status(db),
        "generatedAt": iso(utcnow()),
    }, request)


def _manifest_counts(db: DBSession) -> dict:
    from ..models import Post

    result = {}
    for name, model in (("users", User), ("scopes", Scope), ("sources", Source), ("posts", Post), ("events", Event), ("evidence", Evidence), ("tasks", Task), ("reports", Report), ("auditLogs", AuditLog)):
        result[name] = int(db.scalar(select(func.count()).select_from(model)) or 0)
    return result


@router.post("/backups")
def create_backup(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(ops_dependency),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    settings = get_settings()

    def handler():
        now = utcnow()
        backup = Backup(filename="pending", status="running", created_by=user.id, manifest={})
        db.add(backup)
        db.flush()
        filename = f"fsr-backup-{now.strftime('%Y%m%dT%H%M%SZ')}-{backup.id}.json"
        manifest = {
            "schemaVersion": "001", "backupId": backup.id, "createdAt": now.isoformat(),
            "engine": settings.database_kind, "tables": _manifest_counts(db), "createdBy": user.id,
            "note": "本地逻辑备份清单（元数据与计数，不含业务数据）；生产完整 pg_dump 由部署环境执行。",
            "restore": {"destructive": False, "requiresDrill": True},
        }
        raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
        backup_dir = os.path.join(settings.storage_dir, "backups")
        manifest_path = os.path.join(backup_dir, filename)
        file_written = False
        try:
            os.makedirs(backup_dir, exist_ok=True)
            with open(manifest_path, "wb") as handle:
                handle.write(raw)
            file_written = True
        except Exception:
            file_written = False
        manifest["manifestPath"] = manifest_path if file_written else None
        manifest["fileWritten"] = file_written
        backup.filename = filename
        backup.status = "completed" if file_written else "failed"
        backup.size_bytes = len(raw)
        backup.checksum = "sha256:" + hashlib.sha256(raw).hexdigest()
        backup.manifest = manifest
        audit_event(
            db, request, user, "backup.create", "backup", backup.id,
            result="ok" if file_written else "failed",
            diff={"filename": filename, "checksum": backup.checksum, "sizeBytes": backup.size_bytes, "schemaVersion": "001", "fileWritten": file_written},
        )
        db.commit()
        if not file_written:
            raise ApiError(503, "BACKUP_WRITE_FAILED", "备份清单写入失败，未生成可用备份。", retryable=True)
        return wrap(backup_dict(backup), request), 201

    return idempotent(db, user, request, "backup.create", data, handler)


@router.get("/backups")
def list_backups(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(Backup).order_by(Backup.created_at.desc()).limit(100)).all()
    return wrap({"items": [backup_dict(b) for b in rows], "total": len(rows)}, request)


@router.post("/restore-drills")
def create_restore_drill(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(ops_dependency),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    backup_id = pick(data, "backupId", "backup_id")

    def handler():
        settings = get_settings()
        backup = db.get(Backup, str(backup_id)) if backup_id else db.scalar(select(Backup).order_by(Backup.created_at.desc()).limit(1))
        if backup_id and backup is None:
            raise ApiError(404, "NOT_FOUND", "备份记录不存在。")
        now = utcnow()
        if backup is not None:
            artifact = backup_service.verify_backup_artifact(backup, settings.storage_dir)
        else:
            artifact = {
                "ok": False, "checks": [], "filename": None, "sizeBytes": None,
                "filePresent": False, "storageManaged": False,
            }
        checklist = [
            {"item": "备份记录存在", "passed": backup is not None},
            {"item": "校验和已记录", "passed": bool(backup and backup.checksum)},
            {"item": "清单包含 schema 版本与表计数", "passed": bool(backup and (backup.manifest or {}).get("schemaVersion") and (backup.manifest or {}).get("tables"))},
            *artifact["checks"],
            {"item": "未覆盖生产数据（演练模式）", "passed": True},
            {"item": "恢复后重新校准人员与权限版本", "passed": True, "note": "由运维在隔离环境按清单人工核验；本接口不修改任何人员/内容。"},
        ]
        completed = bool(
            backup is not None
            and backup.status in ("completed", "verified")
            and artifact["ok"]
            and all(item.get("passed") for item in checklist)
        )
        checks: Dict[str, Any] = {
            "mode": "artifact_verification",
            "destructive": False,
            "productionDataOverwritten": False,
            "backupId": backup.id if backup else None,
            "backupFound": backup is not None,
            "schemaVersion": "001",
            "artifactOk": artifact["ok"],
            "artifactFilePresent": artifact["filePresent"],
            "artifactSizeBytes": artifact["sizeBytes"],
            "artifactChecks": artifact["checks"],
            "checklist": checklist,
            "note": "非破坏性备份完整性校验：核对受管目录、文件存在、大小、SHA-256、JSON、schema 与 backupId；不执行恢复，不覆盖生产数据。",
            "rpoNote": "实际 RPO/RTO 需在隔离环境按部署备份策略实测。",
        }
        drill = RestoreDrill(
            backup_id=backup.id if backup else None,
            status="completed" if completed else "failed",
            checks=checks,
            performed_by=user.id,
            finished_at=now,
        )
        db.add(drill)
        db.flush()
        audit_event(
            db, request, user, "restore_drill.create", "restore_drill", drill.id,
            result="ok" if completed else "failed",
            diff={"backupId": drill.backup_id, "mode": "artifact_verification", "destructive": False, "artifactOk": artifact["ok"], "checksPassed": all(c.get("passed") for c in checklist)},
        )
        db.commit()
        return wrap(drill_dict(drill), request), 201

    return idempotent(db, user, request, "restore_drill.create", data, handler)


@router.get("/restore-drills")
def list_restore_drills(request: Request, user=Depends(ops_dependency), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(RestoreDrill).order_by(RestoreDrill.created_at.desc()).limit(100)).all()
    return wrap({"items": [drill_dict(d) for d in rows], "total": len(rows)}, request)


# ---------------------------------------------------------------------------
# Admin model evaluation, activation and rollback (AC-53)
# ---------------------------------------------------------------------------


@router.post("/admin/models/evaluate")
def evaluate_admin_model(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    from ..services.model_eval import DEFAULT_PROMPT_TEMPLATE, ModelEvalError, evaluate_model

    data = body_dict(payload)
    model_id = pick(data, "modelId", "model_id")
    if model_id is not None and (not isinstance(model_id, str) or not model_id.strip()):
        raise validation_error("modelId", "modelId 必须是非空字符串。", "type_error")
    prompt_template = pick(data, "promptTemplate", "prompt_template", default=DEFAULT_PROMPT_TEMPLATE)
    if not isinstance(prompt_template, str) or not prompt_template.strip():
        raise validation_error("promptTemplate", "promptTemplate 必须是非空字符串。", "type_error")
    prompt_template = prompt_template.strip()
    threshold_raw = pick(data, "threshold", default=0.8)
    if isinstance(threshold_raw, bool) or not isinstance(threshold_raw, (int, float)):
        raise validation_error("threshold", "threshold 必须是 0 到 1 之间的数字。", "type_error")
    threshold = float(threshold_raw)
    if not 0.0 <= threshold <= 1.0:
        raise validation_error("threshold", "threshold 必须在 0 到 1 之间。", "range")
    activate = parse_bool(data.get("activate"), False)
    case_ids = pick(data, "caseIds", "case_ids")
    if case_ids is not None:
        if (
            not isinstance(case_ids, list)
            or not case_ids
            or any(not isinstance(item, str) or not item.strip() for item in case_ids)
        ):
            raise validation_error("caseIds", "caseIds 必须是非空字符串数组。", "type_error")
        case_ids = [item.strip() for item in case_ids]

    def handler():
        try:
            result = evaluate_model(
                db,
                model_id=model_id.strip() if isinstance(model_id, str) else None,
                prompt_template=prompt_template,
                threshold=threshold,
                activate=activate,
                case_ids=case_ids,
                actor_id=user.id,
                request=request,
            )
        except ModelEvalError as exc:
            raise ApiError(exc.status_code, exc.code, exc.message, retryable=exc.retryable) from exc
        return wrap(result, request), 200

    return idempotent(db, user, request, "admin.model.evaluate", data, handler)


@router.post("/admin/models/rollback")
def rollback_admin_model(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    from ..services.model_eval import ModelEvalError, rollback_model

    data = body_dict(payload)
    run_id = pick(data, "runId", "run_id")
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise validation_error("runId", "runId 必须是非空字符串。", "type_error")

    def handler():
        try:
            result = rollback_model(
                db,
                run_id=run_id.strip() if isinstance(run_id, str) else None,
                actor_id=user.id,
                request=request,
            )
        except ModelEvalError as exc:
            raise ApiError(exc.status_code, exc.code, exc.message, retryable=exc.retryable) from exc
        return wrap(result, request), 200

    return idempotent(db, user, request, "admin.model.rollback", data, handler)


@router.get("/admin/models/evaluations")
def list_admin_model_evaluations(
    request: Request,
    limit: Optional[str] = None,
    user=Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    from ..services.model_eval import MAX_EVAL_HISTORY, list_evaluations

    limit_value = (
        limit_param(limit, default=MAX_EVAL_HISTORY, maximum=MAX_EVAL_HISTORY)
        if limit is not None
        else MAX_EVAL_HISTORY
    )
    return wrap(list_evaluations(db, limit=limit_value), request)
