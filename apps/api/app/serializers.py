from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DBSession

from .common import iso, mask_value
from .db import utcnow
from .domain import (
    current_revision,
    entity_names,
    event_origin_family,
    topics_for_event,
)
from .models import (
    AuditLog,
    Backup,
    Channel,
    Collection,
    CollectionItem,
    Comment,
    Delivery,
    DeliveryReceipt,
    Entity,
    EntityAlias,
    EntityRelation,
    Event,
    EventEvidence,
    EventRevision,
    Evidence,
    Impact,
    InboxItem,
    Job,
    Membership,
    Monitor,
    MonitorDiff,
    Observation,
    Post,
    Preference,
    Profile,
    ProfileRevision,
    Reading,
    Report,
    ReportEdition,
    ReportExport,
    ReportTemplate,
    RestoreDrill,
    Review,
    Rule,
    SavedView,
    Scope,
    SearchChunk,
    Source,
    SourcePack,
    Task,
    TaskHistory,
    Topic,
    TopicEvent,
    User,
    Watch,
)
from .policy import ROLE_ACTIONS, can_read, is_active, user_memberships

CONTENT_CHANNELS = frozenset(("ai_dev", "hardtech", "product_business", "industry"))


def event_channel_map(db: DBSession, event_ids: List[str]) -> Dict[str, List[str]]:
    """Derive event content channels from linked evidence sources (most linked first)."""
    ids = [str(eid) for eid in event_ids if eid]
    if not ids:
        return {}
    rows = db.execute(
        select(EventEvidence.event_id, Source.config)
        .join(Evidence, Evidence.id == EventEvidence.evidence_id)
        .join(Post, Post.id == Evidence.post_id)
        .join(Source, Source.id == Post.source_id)
        .where(EventEvidence.event_id.in_(ids))
    ).all()
    counts: Dict[str, Dict[str, int]] = {}
    for event_id, config in rows:
        if not isinstance(config, dict):
            continue
        channel = config.get("channel")
        if channel not in CONTENT_CHANNELS:
            continue
        per_event = counts.setdefault(str(event_id), {})
        per_event[channel] = per_event.get(channel, 0) + 1
    return {
        event_id: sorted(per_channel, key=lambda c: (-per_channel[c], c))
        for event_id, per_channel in counts.items()
    }


def scope_dict(scope: Scope) -> dict:
    return {
        "id": scope.id,
        "name": scope.name,
        "kind": scope.kind,
        "parentId": scope.parent_id,
        "ownerId": scope.owner_id,
        "description": scope.description,
        "createdAt": iso(scope.created_at),
        "updatedAt": iso(scope.updated_at),
    }


def user_dict(db: DBSession, user: User, *, include_memberships: bool = True) -> dict:
    roles = set(user.roles or [])
    memberships = []
    for m in user_memberships(db, user.id):
        scope = db.get(Scope, m.scope_id)
        roles.add(m.role)
        if include_memberships:
            memberships.append({
                "id": m.id,
                "scopeId": m.scope_id,
                "scopeName": scope.name if scope else m.scope_id,
                "scopeKind": scope.kind if scope else None,
                "role": m.role,
                "isResponsible": m.is_responsible,
            })
    return {
        "id": user.id,
        "email": user.email,
        "displayName": user.display_name,
        "status": user.status,
        "roles": sorted(roles),
        "globalRoles": list(user.roles or []),
        "policyVersion": user.policy_version,
        "memberships": memberships,
        "lastLoginAt": iso(user.last_login_at),
        "createdAt": iso(user.created_at),
    }


def member_dict(db: DBSession, membership: Membership, user: Optional[User] = None) -> dict:
    user = user or db.get(User, membership.user_id)
    scope = db.get(Scope, membership.scope_id)
    return {
        "id": membership.id,
        "userId": membership.user_id,
        "email": user.email if user else None,
        "displayName": user.display_name if user else None,
        "userStatus": user.status if user else None,
        "scopeId": membership.scope_id,
        "scopeName": scope.name if scope else None,
        "role": membership.role,
        "isResponsible": membership.is_responsible,
        "createdAt": iso(membership.created_at),
    }


def preference_dict(pref: Preference) -> dict:
    return {
        "id": pref.id,
        "userId": pref.user_id,
        "timezone": pref.timezone,
        "language": pref.language,
        "theme": pref.theme,
        "density": pref.density,
        "quietStart": pref.quiet_start,
        "quietEnd": pref.quiet_end,
        "quiet": {"from": pref.quiet_start, "to": pref.quiet_end},
        "digestMode": pref.digest_mode,
        "reducedTopics": list(pref.reduced_topics or []),
        "onboardingDone": pref.onboarding_done,
        "updatedAt": iso(pref.updated_at),
    }


def get_preference(db: DBSession, user: User) -> Preference:
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    if pref is None:
        pref = Preference(user_id=user.id)
        db.add(pref)
        db.flush()
    return pref


# ---------------------------------------------------------------------------
# Sources, packs, channels
# ---------------------------------------------------------------------------


def source_dict(source: Source) -> dict:
    health = "error" if source.state == "error" or source.consecutive_failures >= source.health_threshold else (
        "degraded" if source.consecutive_failures > 0 else ("paused" if source.state == "paused" else "ok")
    )
    cursor = dict(source.cursor or {})
    config = source.config if isinstance(source.config, dict) else {}
    return {
        "id": source.id,
        "name": source.name,
        "provider": source.provider,
        "url": source.url,
        "normalizedKey": source.normalized_key,
        "scopeId": source.scope_id,
        "classification": source.classification,
        "ownerId": source.owner_id,
        "rights": source.rights,
        "scheduleSeconds": source.schedule_seconds,
        "schedule": source.schedule_seconds,
        "state": source.state,
        "status": source.state,
        "config": mask_value(source.config or {}),
        "category": config.get("category"),
        "channel": config.get("channel"),
        "subcategory": config.get("subcategory"),
        "qualityTier": config.get("qualityTier") or ("unclassified" if not config.get("catalogId") else None),
        "cursor": cursor,
        "watermark": cursor.get("lastItemId") or cursor.get("lastRunAt") or cursor.get("lastPublishedAt"),
        "lastRunAt": iso(source.last_run_at),
        "lastOkAt": iso(source.last_ok_at),
        "lastSuccessAt": iso(source.last_ok_at),
        "lastError": source.last_error,
        "consecutiveFailures": source.consecutive_failures,
        "healthThreshold": source.health_threshold,
        "health": health,
        "healthDetail": {
            "state": health,
            "lastError": source.last_error,
            "lastSuccessAt": iso(source.last_ok_at),
            "consecutiveFailures": source.consecutive_failures,
        },
        "createdAt": iso(source.created_at),
        "updatedAt": iso(source.updated_at),
    }


def pack_dict(db: DBSession, pack: SourcePack, user: Optional[User] = None) -> dict:
    from .models import PackSource

    source_ids = list(db.scalars(select(PackSource.source_id).where(PackSource.pack_id == pack.id)).all())
    readable_source_ids = []
    for sid in source_ids:
        src = db.get(Source, sid)
        if src is None:
            continue
        if user is not None and not can_read(db, user, scope_id=src.scope_id, classification=src.classification, object_type="source", object_id=src.id):
            continue
        readable_source_ids.append(sid)
    return {
        "id": pack.id,
        "name": pack.name,
        "description": pack.description,
        "scopeId": pack.scope_id,
        "enabled": pack.enabled,
        "sourceIds": source_ids,
        "sources": [source_dict(db.get(Source, sid)) for sid in readable_source_ids],
        "sourceCount": len(source_ids),
        "accessibleSourceCount": len(readable_source_ids),
        "empty": len(source_ids) == 0,
        "createdAt": iso(pack.created_at),
        "updatedAt": iso(pack.updated_at),
    }


def safe_channel_dict(channel: Channel) -> dict:
    config = channel.config or {}
    safe_config: Dict[str, Any] = {}
    for key, value in config.items():
        low = str(key).lower()
        if any(word in low for word in ("secret", "token", "password", "webhook", "authorization", "cookie", "apikey", "api_key", "credential")):
            safe_config[key] = "[redacted]"
        elif isinstance(value, str) and ("://" in value):
            # Never expose full webhook URLs with embedded secrets.
            try:
                from urllib.parse import urlsplit

                parts = urlsplit(value)
                safe_config[key] = f"{parts.scheme}://{parts.hostname or 'host'}/[redacted]"
            except Exception:
                safe_config[key] = "[redacted]"
        elif isinstance(value, dict):
            safe_config[key] = mask_value(value)
        else:
            safe_config[key] = value
    ref = channel.credential_ref
    if ref:
        tail = ref[-4:] if len(ref) > 4 else ""
        masked_ref = "****" + tail if tail else "****"
    else:
        masked_ref = None
    return {
        "id": channel.id,
        "kind": channel.kind,
        "name": channel.name,
        "scopeId": channel.scope_id,
        "configRef": channel.config_ref,
        "credentialRefMasked": masked_ref,
        "hasCredentialRef": bool(ref),
        "enabled": channel.enabled,
        "approved": channel.approved,
        "config": safe_config,
        "external": channel.kind != "in_app",
        "status": "enabled" if channel.enabled and channel.approved else ("pending_approval" if channel.enabled else "disabled"),
        "createdAt": iso(channel.created_at),
        "updatedAt": iso(channel.updated_at),
    }


# ---------------------------------------------------------------------------
# Posts, evidence, events
# ---------------------------------------------------------------------------


def post_dict(db: DBSession, post, *, include_content: bool = False) -> dict:
    source = db.get(Source, post.source_id)
    raw = post.raw if isinstance(post.raw, dict) else {}
    channel = raw.get("channel") if raw.get("channel") in CONTENT_CHANNELS else None
    data = {
        "id": post.id,
        "type": "post",
        "sourceId": post.source_id,
        "sourceName": source.name if source else None,
        "scopeId": post.scope_id,
        "classification": post.classification,
        "title": post.title,
        "url": post.canonical_url,
        "canonicalUrl": post.canonical_url,
        "language": post.language,
        "contentLevel": post.content_level,
        "publishedAt": iso(post.published_at),
        "observedAt": iso(post.observed_at),
        "publishedEstimated": post.published_estimated,
        "isHistorical": post.is_historical,
        "originFamily": post.origin_family,
        "currentRev": post.current_rev,
        "status": post.status,
        "retrievable": post.content_level != "link_only",
        "channel": channel,
        "subcategory": raw.get("subcategory"),
        "sourceTier": raw.get("qualityTier"),
        "sourceCategory": raw.get("category"),
        "catalogId": raw.get("catalogId"),
    }
    if post.content_level != "link_only":
        data["summary"] = post.summary or (post.content[:280] if post.content else "")
        if include_content or post.content_level == "licensed_full":
            data["content"] = post.content if post.content_level == "licensed_full" else (post.summary or "")
    return data


def evidence_dict(db: DBSession, evidence: Evidence, *, link_stance: Optional[str] = None, include_event_ids: bool = False) -> dict:
    post = db.get(Post, evidence.post_id)
    source = db.get(Source, post.source_id) if post else None
    from .models import PostRevision

    rev = db.get(PostRevision, evidence.post_revision_id)
    rights = evidence.rights
    content_level = post.content_level if post else rights
    retrievable = rights != "link_only" and content_level != "link_only"
    data = {
        "id": evidence.id,
        "postId": evidence.post_id,
        "postRevisionId": evidence.post_revision_id,
        "title": post.title if post else None,
        "publisher": source.name if source else None,
        "source": source.name if source else None,
        "sourceId": post.source_id if post else None,
        "sourceKind": source.provider if source else None,
        "url": post.canonical_url if post else None,
        "canonicalUrl": post.canonical_url if post else None,
        "publishedAt": iso(post.published_at if post else None),
        "observedAt": iso(post.observed_at if post else None),
        "rev": rev.rev if rev else (post.current_rev if post else 1),
        "rights": rights,
        "contentLevel": content_level,
        "status": evidence.status,
        "retrievable": retrievable,
        "originFamily": evidence.origin_family,
        "locator": evidence.locator,
        "scopeId": evidence.scope_id,
        "classification": evidence.classification,
        "digest": evidence.digest,
        "stance": link_stance or "support",
        "createdAt": iso(evidence.created_at),
    }
    if retrievable:
        data["quote"] = evidence.quote
        if content_level == "licensed_full" and post is not None:
            data["content"] = post.content
            data["body"] = post.content
    if include_event_ids:
        event_ids = db.scalars(
            select(EventEvidence.event_id).where(EventEvidence.evidence_id == evidence.id)
        ).all()
        data["eventIds"] = sorted(set(event_ids))
    return data


def _watch_set(db: DBSession, user: User) -> List[Watch]:
    return list(db.scalars(select(Watch).where(Watch.user_id == user.id)).all())


def event_item(
    db: DBSession,
    user: User,
    event: Event,
    *,
    watches: Optional[List[Watch]] = None,
    channel_map: Optional[Dict[str, List[str]]] = None,
) -> dict:
    event = event
    ev_count = db.scalar(select(func.count(EventEvidence.id)).where(EventEvidence.event_id == event.id)) or 0
    origin_count = db.scalar(
        select(func.count(func.distinct(Evidence.origin_family)))
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
    ) or 0
    topics = topics_for_event(db, user, event)
    topic_ids = {t.id for t in topics}
    watches = watches if watches is not None else _watch_set(db, user)
    followed = False
    for w in watches:
        if w.target_type == "event" and w.target_id == event.id:
            followed = True
        elif w.target_type == "entity" and event.subject_entity_id and w.target_id == event.subject_entity_id:
            followed = True
        elif w.target_type == "topic" and w.target_id in topic_ids:
            followed = True
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    reduced = False
    if pref and pref.reduced_topics:
        reduced_set = set(pref.reduced_topics or [])
        if reduced_set & (topic_ids | {t.name for t in topics}) or (event.subject_entity_id and event.subject_entity_id in reduced_set) or (event.subject in reduced_set):
            reduced = True
    reading = db.scalar(select(Reading).where(Reading.user_id == user.id, Reading.event_id == event.id))
    unread = reading is None or reading.read_rev < event.current_rev
    has_update = reading is not None and reading.read_rev < event.current_rev
    reasons: List[str] = []
    if followed:
        reasons.append("已关注")
    if topics:
        reasons.append("命中专题：" + "、".join(t.name for t in topics[:2]))
    if event.score >= 75:
        reasons.append("高影响事件")
    if reduced:
        reasons.append("已减少此类推荐")
    channels = (channel_map if channel_map is not None else event_channel_map(db, [event.id])).get(event.id, [])
    return {
        "id": event.id,
        "type": "event",
        "title": event.title,
        "headline": event.headline,
        "summary": event.summary,
        "score": event.score,
        "scoreComponents": event.score_components or {},
        "scoringVersion": event.scoring_version,
        "verification": event.verification,
        "status": event.status,
        "action": event.action,
        "channel": channels[0] if channels else None,
        "channels": channels,
        "subject": event.subject,
        "subjectEntityId": event.subject_entity_id,
        "object": event.object,
        "occurredAt": iso(event.occurred_at),
        "firstPublishedAt": iso(event.first_published_at),
        "effectiveAt": iso(event.effective_at),
        "sourceCount": int(ev_count),
        "originCount": int(origin_count),
        "reasons": reasons,
        "followed": followed,
        "reduced": reduced,
        "unread": unread,
        "hasUpdate": has_update,
        "scopeId": event.scope_id,
        "classification": event.classification,
        "changeType": event.change_type,
        "currentRev": event.current_rev,
        "topics": [{"id": t.id, "name": t.name} for t in topics],
        "mergedIntoId": event.merged_into_id,
        "createdAt": iso(event.created_at),
        "updatedAt": iso(event.updated_at),
    }


def event_revision_dict(revision: EventRevision) -> dict:
    return {
        "id": revision.id,
        "eventId": revision.event_id,
        "rev": revision.rev,
        "headline": revision.headline,
        "summary": revision.summary,
        "facts": revision.facts or [],
        "unresolved": revision.unresolved or [],
        "status": revision.status,
        "score": revision.score,
        "scoreComponents": revision.score_components or {},
        "verification": revision.verification,
        "changeReason": revision.change_reason,
        "createdBy": revision.created_by,
        "createdAt": iso(revision.created_at),
    }


def evidence_rows_for_event(db: DBSession, event: Event) -> List[tuple]:
    rows = db.execute(
        select(EventEvidence, Evidence, Post, Source)
        .join(Evidence, Evidence.id == EventEvidence.evidence_id)
        .join(Post, Post.id == Evidence.post_id)
        .outerjoin(Source, Source.id == Post.source_id)
        .where(EventEvidence.event_id == event.id)
        .order_by(Post.published_at.asc(), Evidence.id.asc())
    ).all()
    return list(rows)


def impact_dict(db: DBSession, impact: Impact, *, user: Optional[User] = None) -> dict:
    rev = db.get(ProfileRevision, impact.profile_revision_id)
    profile = db.get(Profile, rev.profile_id) if rev else None
    expiry = rev.expiry if rev else None
    expired = bool(expiry and (expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry.astimezone(timezone.utc)) < utcnow())
    evidence_ids = list(impact.evidence_ids or [])
    if user is not None:
        readable_ids = []
        for eid in evidence_ids:
            ev = db.get(Evidence, eid)
            if ev is not None and can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
                readable_ids.append(eid)
        evidence_ids = readable_ids
    return {
        "id": impact.id,
        "eventRevisionId": impact.event_revision_id,
        "profileRevisionId": impact.profile_revision_id,
        "profileId": profile.id if profile else None,
        "profileName": profile.name if profile else None,
        "profileRev": rev.rev if rev else None,
        "scopeId": impact.scope_id,
        "classification": impact.classification,
        "hypothesis": impact.hypothesis,
        "condition": impact.condition,
        "check": impact.check,
        "evidenceIds": evidence_ids,
        "status": impact.status,
        "generatedBy": impact.generated_by,
        "model": impact.model,
        "analysisVersion": impact.analysis_version,
        "profileExpired": expired,
        "profileExpiry": iso(expiry),
        "profileReviewedBy": rev.reviewed_by if rev else None,
        "createdAt": iso(impact.created_at),
        "updatedAt": iso(impact.updated_at),
    }


# ---------------------------------------------------------------------------
# Collaboration
# ---------------------------------------------------------------------------


def comment_dict(db: DBSession, comment: Comment) -> dict:
    author = db.get(User, comment.author_id)
    deleted = comment.deleted_at is not None
    return {
        "id": comment.id,
        "objectType": comment.object_type,
        "objectId": comment.object_id,
        "eventRevisionId": comment.event_revision_id,
        "parentId": comment.parent_id,
        "authorId": comment.author_id,
        "author": {"id": author.id, "displayName": author.display_name, "email": author.email} if author else None,
        "body": "该评论已删除" if deleted else comment.body,
        "mentions": list(comment.mentions or []),
        "visibilityScopeId": comment.visibility_scope_id,
        "classification": comment.classification,
        "editedAt": iso(comment.edited_at),
        "edited": comment.edited_at is not None,
        "deletedAt": iso(comment.deleted_at),
        "deleted": deleted,
        "createdAt": iso(comment.created_at),
        "updatedAt": iso(comment.updated_at),
    }


def task_history_dict(row: TaskHistory) -> dict:
    return {
        "id": row.id,
        "taskId": row.task_id,
        "actorId": row.actor_id,
        "action": row.action,
        "before": row.before or {},
        "after": row.after or {},
        "reason": row.reason,
        "createdAt": iso(row.created_at),
    }


def task_dict(db: DBSession, task: Task, *, include_history: bool = False) -> dict:
    creator = db.get(User, task.creator_id)
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    event = db.get(Event, task.event_id) if task.event_id else None
    due = task.due_at
    overdue = False
    if due is not None:
        due_aware = due.replace(tzinfo=timezone.utc) if due.tzinfo is None else due
        overdue = due_aware < utcnow() and task.status not in ("done", "cancelled")
    data = {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "eventId": task.event_id,
        "eventRevisionId": task.event_revision_id,
        "eventTitle": event.headline if event else None,
        "scopeId": task.scope_id,
        "classification": task.classification,
        "creatorId": task.creator_id,
        "creator": {"id": creator.id, "displayName": creator.display_name} if creator else None,
        "assigneeId": task.assignee_id,
        "assignee": {"id": assignee.id, "displayName": assignee.display_name} if assignee else None,
        "assigneeRole": task.assignee_role,
        "dueAt": iso(task.due_at),
        "overdue": overdue,
        "status": task.status,
        "outcome": task.outcome,
        "conclusion": task.conclusion,
        "evidenceIds": list(task.evidence_ids or []),
        "blockedReason": task.blocked_reason,
        "version": task.version,
        "createdAt": iso(task.created_at),
        "updatedAt": iso(task.updated_at),
    }
    if include_history:
        rows = db.scalars(select(TaskHistory).where(TaskHistory.task_id == task.id).order_by(TaskHistory.created_at.asc())).all()
        data["history"] = [task_history_dict(r) for r in rows]
    return data


# ---------------------------------------------------------------------------
# Topics, profiles, review, rules, delivery, reports
# ---------------------------------------------------------------------------


def topic_dict(topic: Topic) -> dict:
    return {
        "id": topic.id,
        "name": topic.name,
        "description": topic.description,
        "question": topic.question,
        "include": topic.include or {},
        "exclude": topic.exclude or [],
        "scopeId": topic.scope_id,
        "classification": topic.classification,
        "ownerId": topic.owner_id,
        "pinnedConclusion": topic.pinned_conclusion,
        "reviewDate": iso(topic.review_date),
        "archived": topic.archived,
        "createdAt": iso(topic.created_at),
        "updatedAt": iso(topic.updated_at),
    }


def profile_revision_dict(rev: ProfileRevision) -> dict:
    expired = False
    if rev.expiry is not None:
        expiry = rev.expiry.replace(tzinfo=timezone.utc) if rev.expiry.tzinfo is None else rev.expiry
        expired = expiry < utcnow()
    return {
        "id": rev.id,
        "profileId": rev.profile_id,
        "rev": rev.rev,
        "focus": rev.focus,
        "dependencies": rev.dependencies or {},
        "region": rev.region,
        "expiry": iso(rev.expiry),
        "expired": expired,
        "restrictions": rev.restrictions or {},
        "status": rev.status,
        "createdBy": rev.created_by,
        "reviewedBy": rev.reviewed_by,
        "reviewReason": rev.review_reason,
        "createdAt": iso(rev.created_at),
        "updatedAt": iso(rev.updated_at),
    }


def profile_dict(db: DBSession, profile: Profile, *, include_revisions: bool = True) -> dict:
    revisions = list(
        db.scalars(select(ProfileRevision).where(ProfileRevision.profile_id == profile.id).order_by(ProfileRevision.rev.desc())).all()
    )
    current_rev = db.get(ProfileRevision, profile.current_revision_id) if profile.current_revision_id else None
    if current_rev is None and revisions:
        current_rev = revisions[0]
    expired = False
    if current_rev and current_rev.expiry is not None:
        expiry = current_rev.expiry.replace(tzinfo=timezone.utc) if current_rev.expiry.tzinfo is None else current_rev.expiry
        expired = expiry < utcnow()
    data = {
        "id": profile.id,
        "name": profile.name,
        "scopeId": profile.scope_id,
        "classification": profile.classification,
        "status": "expired" if profile.status == "active" and expired else profile.status,
        "expired": expired,
        "ownerId": profile.owner_id,
        "currentRevision": profile.current_revision,
        "currentRevisionId": profile.current_revision_id,
        "activeRevision": profile_revision_dict(current_rev) if current_rev else None,
        "latestRevision": profile_revision_dict(revisions[0]) if revisions else None,
        "createdAt": iso(profile.created_at),
        "updatedAt": iso(profile.updated_at),
    }
    if include_revisions:
        data["revisions"] = [profile_revision_dict(r) for r in revisions]
    return data


def review_dict(db: DBSession, review: Review) -> dict:
    actor = db.get(User, review.created_by) if review.created_by else None
    reviewer = db.get(User, review.reviewer_id) if review.reviewer_id else None
    return {
        "id": review.id,
        "number": review.id,
        "kind": review.kind,
        "title": review.title,
        "sourceRev": review.source_rev,
        "targetRev": review.target_rev,
        "reason": review.reason,
        "status": review.status,
        "reviewerId": review.reviewer_id,
        "reviewer": {"id": reviewer.id, "displayName": reviewer.display_name} if reviewer else None,
        "decisionReason": review.decision_reason,
        "before": review.before or {},
        "after": review.after or {},
        "scopeId": review.scope_id,
        "classification": review.classification,
        "createdBy": review.created_by,
        "createdByUser": {"id": actor.id, "displayName": actor.display_name} if actor else None,
        "decidedAt": iso(review.decided_at),
        "createdAt": iso(review.created_at),
        "updatedAt": iso(review.updated_at),
    }


def rule_dict(db: DBSession, rule: Rule) -> dict:
    owner = db.get(User, rule.owner_id) if rule.owner_id else None
    return {
        "id": rule.id,
        "name": rule.name,
        "ownerId": rule.owner_id,
        "owner": {"id": owner.id, "displayName": owner.display_name} if owner else None,
        "scopeId": rule.scope_id,
        "classification": rule.classification,
        "mode": rule.mode,
        "predicate": rule.predicate or {},
        "destinations": rule.destinations or [],
        "timezone": rule.timezone,
        "quiet": rule.quiet or {},
        "dailyLimit": rule.daily_limit,
        "enabled": rule.enabled,
        "status": rule.status,
        "version": rule.version,
        "createdAt": iso(rule.created_at),
        "updatedAt": iso(rule.updated_at),
    }


def delivery_dict(db: DBSession, delivery: Delivery, *, redact_content: bool = False) -> dict:
    payload = dict(delivery.payload or {})
    reason = dict(delivery.reason or {})
    if redact_content:
        for key in ("title", "body", "summary", "content", "quote", "text", "headline"):
            if key in payload:
                payload[key] = "[redacted]"
        payload.pop("items", None)
        for key in ("webhook", "secret", "token", "url", "webhookUrl"):
            if key in payload:
                payload[key] = "[redacted]"
    receipts = list(db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == delivery.id)).all())
    return {
        "id": delivery.id,
        "deliveryKey": delivery.delivery_key,
        "ruleId": delivery.rule_id,
        "channelId": delivery.channel_id,
        "recipientUserId": delivery.recipient_user_id,
        "eventId": delivery.event_id,
        "eventRevisionId": delivery.event_revision_id,
        "eventRev": delivery.event_rev,
        "postRevisionId": delivery.post_revision_id,
        "mode": delivery.mode,
        "kind": delivery.kind,
        "state": delivery.state,
        "status": delivery.state,
        "reason": reason,
        "attemptCount": delivery.attempt_count,
        "nextAttemptAt": iso(delivery.next_attempt_at),
        "lastError": delivery.last_error,
        "deliveredAt": iso(delivery.delivered_at),
        "scheduledFor": iso(delivery.scheduled_for),
        "payload": payload,
        "receipts": [
            {"id": r.id, "state": r.state, "receipt": r.receipt or {}, "createdAt": iso(r.created_at)}
            for r in receipts
        ],
        "createdAt": iso(delivery.created_at),
        "updatedAt": iso(delivery.updated_at),
    }


def inbox_item_dict(item: InboxItem) -> dict:
    return {
        "id": item.id,
        "kind": item.kind,
        "title": item.title,
        "body": item.body,
        "eventId": item.event_id,
        "eventRevisionId": item.event_revision_id,
        "taskId": item.task_id,
        "deliveryId": item.delivery_id,
        "ruleId": item.rule_id,
        "reason": item.reason or {},
        "readAt": iso(item.read_at),
        "unread": item.read_at is None,
        "createdAt": iso(item.created_at),
    }


def edition_dict(db: DBSession, edition: ReportEdition) -> dict:
    author = db.get(User, edition.author_id)
    approver = db.get(User, edition.approver_id) if edition.approver_id else None
    return {
        "id": edition.id,
        "reportId": edition.report_id,
        "rev": edition.rev,
        "version": edition.version,
        "title": edition.title,
        "sections": edition.sections or [],
        "inputRefs": edition.input_refs or [],
        "status": edition.status,
        "authorId": edition.author_id,
        "author": {"id": author.id, "displayName": author.display_name, "email": author.email} if author else None,
        "approverId": edition.approver_id,
        "approver": {"id": approver.id, "displayName": approver.display_name} if approver else None,
        "audienceScopeId": edition.audience_scope_id,
        "audienceClassification": edition.audience_classification,
        "decisionReason": edition.decision_reason,
        "publishedAt": iso(edition.published_at),
        "mergedIntoEditionId": edition.merged_into_edition_id,
        "watermark": edition.watermark,
        "createdAt": iso(edition.created_at),
        "updatedAt": iso(edition.updated_at),
    }


def template_dict(template: ReportTemplate) -> dict:
    return {
        "id": template.id,
        "name": template.name,
        "kind": template.kind,
        "sections": template.sections or [],
        "scopeId": template.scope_id,
        "createdAt": iso(template.created_at),
    }


def report_dict(db: DBSession, report: Report, *, include_editions: bool = True) -> dict:
    owner = db.get(User, report.owner_id)
    current = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    data = {
        "id": report.id,
        "title": report.title,
        "kind": report.kind,
        "scopeId": report.scope_id,
        "classification": report.classification,
        "ownerId": report.owner_id,
        "owner": {"id": owner.id, "displayName": owner.display_name, "email": owner.email} if owner else None,
        "templateId": report.template_id,
        "status": report.status,
        "currentEditionId": report.current_edition_id,
        "currentEdition": edition_dict(db, current) if current else None,
        "cutoff": iso(report.cutoff),
        "createdAt": iso(report.created_at),
        "updatedAt": iso(report.updated_at),
    }
    if include_editions:
        editions = db.scalars(
            select(ReportEdition).where(ReportEdition.report_id == report.id).order_by(ReportEdition.rev.desc())
        ).all()
        data["editions"] = [edition_dict(db, e) for e in editions]
    return data


def export_dict(export: ReportExport) -> dict:
    return {
        "id": export.id,
        "editionId": export.edition_id,
        "format": export.format,
        "userId": export.user_id,
        "scopeId": export.scope_id,
        "classification": export.classification,
        "watermark": export.watermark,
        "filename": export.filename,
        "createdAt": iso(export.created_at),
    }


def entity_dict(db: DBSession, entity: Entity, *, include_aliases: bool = True) -> dict:
    data = {
        "id": entity.id,
        "type": entity.type,
        "canonicalName": entity.canonical_name,
        "name": entity.canonical_name,
        "domain": entity.domain,
        "qualifiers": entity.qualifiers or {},
        "parentId": entity.parent_id,
        "scopeId": entity.scope_id,
        "classification": entity.classification,
        "ownerId": entity.owner_id,
        "status": entity.status,
        "createdAt": iso(entity.created_at),
        "updatedAt": iso(entity.updated_at),
    }
    if include_aliases:
        aliases = list(db.scalars(select(EntityAlias.alias).where(EntityAlias.entity_id == entity.id)).all())
        data["aliases"] = aliases
    return data


def observation_dict(obs: Observation) -> dict:
    return {
        "id": obs.id,
        "monitorId": obs.monitor_id,
        "field": obs.field,
        "value": obs.value,
        "numericValue": obs.numeric_value,
        "unit": obs.unit,
        "currency": obs.currency,
        "region": obs.region,
        "billingPeriod": obs.billing_period,
        "taxInclusive": obs.tax_inclusive,
        "observedAt": iso(obs.observed_at),
        "sourceRevisionId": obs.source_revision_id,
        "createdAt": iso(obs.created_at),
    }


def monitor_dict(db: DBSession, monitor: Monitor) -> dict:
    diffs = list(db.scalars(select(MonitorDiff).where(MonitorDiff.monitor_id == monitor.id).order_by(MonitorDiff.created_at.desc()).limit(5)).all())
    observations = list(db.scalars(select(Observation).where(Observation.monitor_id == monitor.id).order_by(Observation.observed_at.desc()).limit(5)).all())
    return {
        "id": monitor.id,
        "entityId": monitor.entity_id,
        "name": monitor.name,
        "productName": monitor.product_name,
        "scopeId": monitor.scope_id,
        "classification": monitor.classification,
        "ownerId": monitor.owner_id,
        "regions": monitor.regions or [],
        "currencies": monitor.currencies or [],
        "dimensions": monitor.dimensions or [],
        "sources": monitor.sources or [],
        "frequency": monitor.frequency,
        "state": monitor.state,
        "lastCheckedAt": iso(monitor.last_checked_at),
        "latestDiffs": [diff_dict(d) for d in diffs],
        "latestObservations": [observation_dict(o) for o in observations],
        "createdAt": iso(monitor.created_at),
        "updatedAt": iso(monitor.updated_at),
    }


def diff_dict(diff: MonitorDiff) -> dict:
    percent = None
    if diff.comparable and diff.old_numeric is not None and diff.new_numeric is not None and diff.old_numeric != 0:
        percent = round((diff.new_numeric - diff.old_numeric) / diff.old_numeric * 100.0, 2)
    return {
        "id": diff.id,
        "monitorId": diff.monitor_id,
        "changeType": diff.change_type,
        "oldValue": diff.old_value,
        "newValue": diff.new_value,
        "oldNumeric": diff.old_numeric,
        "newNumeric": diff.new_numeric,
        "unit": diff.unit,
        "currency": diff.currency,
        "scope": diff.scope_desc,
        "scopeDesc": diff.scope_desc,
        "effectiveAt": iso(diff.effective_at),
        "status": diff.status,
        "comparable": diff.comparable,
        "percentChange": percent,
        "changePercent": percent,
        "note": diff.note,
        "evidenceId": diff.evidence_id,
        "costScope": "unit_price_only" if diff.change_type == "price" else None,
        "createdAt": iso(diff.created_at),
    }


def job_dict(job: Job) -> dict:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "progress": job.progress,
        "error": job.error,
        "result": job.result or {},
        "scopeId": job.scope_id,
        "traceId": job.trace_id,
        "generation": job.generation,
        "leaseUntil": iso(job.lease_until),
        "createdBy": job.created_by,
        "createdAt": iso(job.created_at),
        "updatedAt": iso(job.updated_at),
    }


def backup_dict(backup: Backup) -> dict:
    return {
        "id": backup.id,
        "filename": backup.filename,
        "status": backup.status,
        "sizeBytes": backup.size_bytes,
        "checksum": backup.checksum,
        "manifest": backup.manifest or {},
        "createdBy": backup.created_by,
        "createdAt": iso(backup.created_at),
    }


def drill_dict(drill: RestoreDrill) -> dict:
    return {
        "id": drill.id,
        "backupId": drill.backup_id,
        "status": drill.status,
        "checks": drill.checks or {},
        "performedBy": drill.performed_by,
        "finishedAt": iso(drill.finished_at),
        "createdAt": iso(drill.created_at),
    }


def audit_dict(row: AuditLog, *, sanitize_fn=None) -> dict:
    diff = row.diff or {}
    if sanitize_fn is not None:
        diff = sanitize_fn(diff)
    return {
        "id": row.id,
        "actorId": row.actor_id,
        "action": row.action,
        "objectType": row.object_type,
        "objectId": row.object_id,
        "scopeId": row.scope_id,
        "traceId": row.trace_id,
        "result": row.result,
        "diff": diff,
        "ip": row.ip,
        "createdAt": iso(row.created_at),
    }
