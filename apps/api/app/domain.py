from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from .db import utcnow
from .models import (
    Channel,
    CollectionItem,
    Delivery,
    Entity,
    EntityAlias,
    Event,
    EventEvidence,
    EventMapping,
    EventRevision,
    Evidence,
    Grant,
    InboxItem,
    Membership,
    ObjectACL,
    Post,
    Scope,
    SourcePack,
    Topic,
    TopicEvent,
    User,
)
from .policy import (
    ROLE_ACTIONS,
    can_action,
    can_read,
    is_active,
    readable_condition,
    scope_ancestors,
    user_memberships,
)


def event_text(event: Event) -> str:
    return " ".join(
        str(x or "")
        for x in (event.title, event.headline, event.summary, event.subject, event.object, event.action)
    ).lower()


def _include_matches(include: dict, event: Event) -> bool:
    if not isinstance(include, dict) or not include:
        return False
    text = event_text(event)
    checks = []
    keywords = include.get("keywords") or include.get("keyword")
    if isinstance(keywords, str):
        keywords = [keywords]
    if keywords:
        checks.append(any(str(k).lower() in text for k in keywords if str(k).strip()))
    q = include.get("q") or include.get("query")
    if q:
        checks.append(str(q).lower() in text)
    entity_ids = include.get("entityIds") or include.get("entity_ids") or include.get("entities")
    if entity_ids:
        allowed = set(entity_ids)
        checks.append(bool(event.subject_entity_id in allowed))
    actions = include.get("actions") or include.get("action")
    if isinstance(actions, str):
        actions = [actions]
    if actions:
        checks.append(event.action in actions)
    # Optional grouped OR conditions: {"any": [{"keywords": [...]}, ...]}
    any_groups = include.get("any")
    if isinstance(any_groups, list) and any_groups:
        checks.append(any(_include_matches(group, event) for group in any_groups if isinstance(group, dict)))
    return bool(checks) and all(checks)


def _excluded_by_rules(topic: Topic, event: Event) -> bool:
    text = event_text(event)
    for item in topic.exclude or []:
        if isinstance(item, str):
            if item.strip() and item.lower() in text:
                return True
        elif isinstance(item, dict):
            words = item.get("keywords") or item.get("keyword") or []
            if isinstance(words, str):
                words = [words]
            for word in words:
                if str(word).strip() and str(word).lower() in text:
                    return True
            if item.get("action") and item.get("action") == event.action:
                return True
    return False


def auto_topic_match(topic: Topic, event: Event) -> bool:
    if topic.archived:
        return False
    if not _include_matches(topic.include or {}, event):
        return False
    if _excluded_by_rules(topic, event):
        return False
    return True


def readable_topics(db: DBSession, user: User, *, include_archived: bool = False) -> List[Topic]:
    stmt = select(Topic).where(readable_condition(Topic, db, user))
    if not include_archived:
        stmt = stmt.where(Topic.archived == False)  # noqa: E712
    return list(db.scalars(stmt.order_by(Topic.created_at.asc())).all())


def topics_for_event(db: DBSession, user: User, event: Event) -> List[Topic]:
    result: List[Topic] = []
    for topic in readable_topics(db, user, include_archived=True):
        if topic.archived:
            continue
        link = db.scalar(
            select(TopicEvent).where(TopicEvent.topic_id == topic.id, TopicEvent.event_id == event.id)
        )
        if link is not None and link.excluded:
            continue
        if link is not None and not link.excluded:
            result.append(topic)
        elif auto_topic_match(topic, event):
            result.append(topic)
    return result


def resolve_event(db: DBSession, event_id: Optional[str]) -> Optional[Event]:
    if not event_id:
        return None
    event = db.get(Event, event_id)
    seen = set()
    while event is not None and event.merged_into_id and event.id not in seen:
        seen.add(event.id)
        target = db.get(Event, event.merged_into_id)
        if target is None:
            mapping = db.scalar(
                select(EventMapping).where(
                    EventMapping.source_event_id == event.id,
                    EventMapping.kind == "merge",
                    EventMapping.active == True,  # noqa: E712
                )
            )
            target = db.get(Event, mapping.target_event_id) if mapping else None
        if target is None:
            break
        event = target
    return event


def event_origin_family(db: DBSession, event: Event) -> str:
    row = db.scalar(
        select(Evidence.origin_family)
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
        .order_by(Evidence.created_at.asc())
    )
    return row or event.subject or "unknown"


def readable_event_by_id(db: DBSession, user: User, event_id: str) -> Optional[Event]:
    event = resolve_event(db, event_id)
    if event is None:
        return None
    if not can_read(
        db,
        user,
        scope_id=event.scope_id,
        classification=event.classification,
        owner_id=event.owner_id,
        object_type="event",
        object_id=event.id,
    ):
        return None
    return event


def normalize_refs(refs: Any) -> List[dict]:
    result: List[dict] = []
    if refs is None:
        return result
    if not isinstance(refs, list):
        refs = [refs]
    for ref in refs:
        if isinstance(ref, str):
            value = ref.strip()
            if not value:
                continue
            if value.startswith(("evt-", "evt_")):
                result.append({"type": "event", "id": value})
            elif value.startswith(("evd-", "evd_")):
                result.append({"type": "evidence", "id": value})
            elif value.startswith(("post-", "post_")):
                result.append({"type": "post", "id": value})
            else:
                result.append({"type": "auto", "id": value})
        elif isinstance(ref, dict):
            ref_type = ref.get("type") or ref.get("kind")
            ref_id = ref.get("id") or ref.get("eventId") or ref.get("evidenceId") or ref.get("postId")
            if ref_id and not ref_type:
                if ref.get("eventId"):
                    ref_type = "event"
                elif ref.get("evidenceId"):
                    ref_type = "evidence"
                elif ref.get("postId"):
                    ref_type = "post"
            if ref_id:
                result.append({"type": str(ref_type or "auto"), "id": str(ref_id)})
    return result


def resolve_refs(db: DBSession, refs: Any, user: Optional[User] = None, *, require_readable: bool = True) -> List[dict]:
    normalized = normalize_refs(refs)
    output = []
    for ref in normalized:
        ref_type, ref_id = ref["type"], ref["id"]
        obj = None
        if ref_type in ("auto", "event"):
            obj = db.get(Event, ref_id)
            if obj is not None or ref_type == "event":
                ref_type = "event"
        if obj is None and ref_type in ("auto", "evidence"):
            obj = db.get(Evidence, ref_id)
            if obj is not None or ref_type == "evidence":
                ref_type = "evidence"
        if obj is None and ref_type in ("auto", "post"):
            obj = db.get(Post, ref_id)
            if obj is not None or ref_type == "post":
                ref_type = "post"
        if obj is None:
            if require_readable:
                from .security import ApiError

                raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
            continue
        if user is not None and require_readable:
            if not can_read(
                db,
                user,
                scope_id=obj.scope_id,
                classification=obj.classification,
                owner_id=getattr(obj, "owner_id", None),
                object_type=ref_type,
                object_id=obj.id,
            ):
                from .security import ApiError

                raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        output.append({"type": ref_type, "id": obj.id})
    return output


_CLASS_RANK = {"internal": 0, "restricted": 1}


def audience_can_read_object(db: DBSession, audience_scope_id: str, audience_classification: str, obj_scope_id: str, obj_classification: str) -> bool:
    audience_scope = db.get(Scope, audience_scope_id)
    obj_scope = db.get(Scope, obj_scope_id)
    if audience_scope is None or obj_scope is None:
        return False
    audience_ancestors = {s.id for s in scope_ancestors(db, audience_scope_id)}
    if obj_scope_id not in audience_ancestors:
        return False
    if _CLASS_RANK.get(obj_classification, 1) > _CLASS_RANK.get(audience_classification, 1):
        return False
    # Explicit deny ACL for the audience scope cannot be proven safe for all members,
    # so audience refs rely on scope/classification containment only.
    return True


def check_refs_audience(db: DBSession, refs: List[dict], audience_scope_id: str, audience_classification: str) -> List[dict]:
    failures: List[dict] = []
    audience_scope = db.get(Scope, audience_scope_id)
    if audience_scope is None:
        return [{"type": "audience", "id": audience_scope_id, "reason": "目标受众范围不存在"}]
    for ref in refs:
        ref_type, ref_id = ref.get("type"), ref.get("id")
        if ref_type == "event":
            obj = db.get(Event, ref_id)
            if obj is None:
                failures.append({"type": ref_type, "id": ref_id, "reason": "引用不存在"})
                continue
            if not audience_can_read_object(db, audience_scope_id, audience_classification, obj.scope_id, obj.classification):
                failures.append({"type": ref_type, "id": ref_id, "reason": "事件对目标受众不可读"})
            # Every evidence attached to a referenced event must also be within audience rights.
            evs = db.scalars(select(Evidence).join(EventEvidence, EventEvidence.evidence_id == Evidence.id).where(EventEvidence.event_id == obj.id)).all()
            for ev in evs:
                if not audience_can_read_object(db, audience_scope_id, audience_classification, ev.scope_id, ev.classification):
                    failures.append({"type": "evidence", "id": ev.id, "reason": "事件证据对目标受众不可读"})
        elif ref_type == "evidence":
            obj = db.get(Evidence, ref_id)
            if obj is None:
                failures.append({"type": ref_type, "id": ref_id, "reason": "引用不存在"})
                continue
            if not audience_can_read_object(db, audience_scope_id, audience_classification, obj.scope_id, obj.classification):
                failures.append({"type": ref_type, "id": ref_id, "reason": "证据对目标受众不可读"})
        elif ref_type == "post":
            obj = db.get(Post, ref_id)
            if obj is None:
                failures.append({"type": ref_type, "id": ref_id, "reason": "引用不存在"})
                continue
            if not audience_can_read_object(db, audience_scope_id, audience_classification, obj.scope_id, obj.classification):
                failures.append({"type": ref_type, "id": ref_id, "reason": "原文对目标受众不可读"})
        else:
            failures.append({"type": str(ref_type), "id": str(ref_id), "reason": "不支持的引用类型"})
    return failures


def _governance_scope_ids(db: DBSession, scope_id: str) -> set:
    scope = db.get(Scope, scope_id)
    if scope is None:
        return set()
    if scope.kind == "company":
        return {scope.id}
    if scope.kind == "personal":
        return {scope.id}
    return {s.id for s in scope_ancestors(db, scope_id) if s.kind != "company"}


def _review_role_at_scope(db: DBSession, user: User, scope_id: str) -> bool:
    ancestors = scope_ancestors(db, scope_id)
    if not ancestors:
        return False
    ancestor_ids = {s.id for s in ancestors}
    memberships = [m for m in user_memberships(db, user.id) if m.scope_id in ancestor_ids]
    if any(m.role in ("reviewer", "team_lead") for m in memberships):
        return True
    global_review_roles = set(user.roles or []) & {"reviewer", "team_lead"}
    if global_review_roles and memberships:
        return True
    now = utcnow()
    grants = db.scalars(
        select(Grant).where(
            Grant.user_id == user.id,
            Grant.scope_id.in_(ancestor_ids),
            Grant.action == "review:decide",
        )
    ).all()
    allowed = False
    for grant in grants:
        if grant.until is not None:
            until = grant.until if grant.until.tzinfo is not None else grant.until.replace(tzinfo=now.tzinfo)
            if until <= now:
                continue
        if grant.effect == "deny":
            return False
        if grant.effect == "allow":
            allowed = True
    return allowed


def has_review_role(
    db: DBSession,
    user: User,
    scope_id: str,
    *,
    classification: str = "internal",
    owner_id: Optional[str] = None,
    object_type: Optional[str] = None,
    object_id: Optional[str] = None,
) -> bool:
    if not is_active(user):
        return False
    if not _review_role_at_scope(db, user, scope_id):
        return False
    # Review capability never bypasses object read authorization. Callers pass the target
    # object's scope/classification/ownership so restricted or revoked targets stay hidden.
    return can_read(
        db,
        user,
        scope_id=scope_id,
        classification=classification,
        owner_id=owner_id,
        object_type=object_type,
        object_id=object_id,
    )


def has_scope_lead_role(db: DBSession, user: User, scope_id: str) -> bool:
    if not is_active(user):
        return False
    if "admin" in (user.roles or []):
        return True
    ancestors = _governance_scope_ids(db, scope_id)
    return any(m.scope_id in ancestors and m.role == "team_lead" for m in user_memberships(db, user.id))


def can_manage_rule(db: DBSession, user: User, rule) -> bool:
    if not is_active(user):
        return False
    if rule.owner_id == user.id:
        return True
    if "admin" in (user.roles or []):
        return True
    return has_review_role(
        db,
        user,
        rule.scope_id,
        classification=rule.classification,
        owner_id=rule.owner_id,
        object_type="rule",
        object_id=rule.id,
    )


def reviewers_for_scope(
    db: DBSession,
    scope_id: str,
    exclude_user_id: Optional[str] = None,
    *,
    classification: str = "internal",
    owner_id: Optional[str] = None,
    object_type: Optional[str] = None,
    object_id: Optional[str] = None,
) -> List[User]:
    found: dict = {}
    users = db.scalars(select(User).where(User.status == "active")).all()
    for user in users:
        if exclude_user_id and user.id == exclude_user_id:
            continue
        if not _review_role_at_scope(db, user, scope_id):
            continue
        if not can_read(
            db,
            user,
            scope_id=scope_id,
            classification=classification,
            owner_id=owner_id,
            object_type=object_type,
            object_id=object_id,
        ):
            continue
        found[user.id] = user
    return list(found.values())


def manager_users_for_scope(db: DBSession, scope_id: str, exclude_user_id: Optional[str] = None) -> List[User]:
    ancestors = _governance_scope_ids(db, scope_id)
    found: dict = {}
    users = db.scalars(select(User).where(User.status == "active")).all()
    for user in users:
        if exclude_user_id and user.id == exclude_user_id:
            continue
        if "admin" in (user.roles or []):
            found[user.id] = user
            continue
        for m in user_memberships(db, user.id):
            if m.scope_id in ancestors and m.role == "team_lead":
                found[user.id] = user
                break
    return list(found.values())


def notify_user(
    db: DBSession,
    user_id: str,
    *,
    kind: str,
    title: str,
    body: str = "",
    dedupe_key: Optional[str] = None,
    event_id: Optional[str] = None,
    event_revision_id: Optional[str] = None,
    task_id: Optional[str] = None,
    delivery_id: Optional[str] = None,
    rule_id: Optional[str] = None,
    reason: Optional[dict] = None,
) -> Optional[InboxItem]:
    user = db.get(User, user_id)
    if user is None or not is_active(user):
        return None
    if dedupe_key:
        existing = db.scalar(select(InboxItem).where(InboxItem.dedupe_key == dedupe_key))
        if existing is not None:
            return existing
    row = InboxItem(
        user_id=user_id,
        kind=kind,
        title=title[:500],
        body=(body or "")[:2000],
        dedupe_key=dedupe_key,
        event_id=event_id,
        event_revision_id=event_revision_id,
        task_id=task_id,
        delivery_id=delivery_id,
        rule_id=rule_id,
        reason=reason or {},
    )
    db.add(row)
    db.flush()
    return row


def pack_source_ids(db: DBSession, pack_id: Optional[str]) -> List[str]:
    if not pack_id:
        return []
    pack = db.get(SourcePack, pack_id)
    if pack is None or not pack.enabled:
        return []
    from .models import PackSource

    return list(db.scalars(select(PackSource.source_id).where(PackSource.pack_id == pack_id)).all())


def source_ids_for_event(db: DBSession, event: Event) -> List[str]:
    rows = db.scalars(
        select(Post.source_id)
        .join(Evidence, Evidence.post_id == Post.id)
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
    ).all()
    return sorted({r for r in rows if r})


def current_revision(db: DBSession, event: Event) -> Optional[EventRevision]:
    revision = db.scalar(
        select(EventRevision).where(EventRevision.event_id == event.id, EventRevision.rev == event.current_rev)
    )
    if revision is None:
        revision = db.scalar(
            select(EventRevision).where(EventRevision.event_id == event.id).order_by(EventRevision.rev.desc())
        )
    return revision


def entity_names(db: DBSession, entity: Entity) -> List[str]:
    aliases = list(db.scalars(select(EntityAlias.alias).where(EntityAlias.entity_id == entity.id)).all())
    return [entity.canonical_name] + [a for a in aliases if a != entity.canonical_name]


def entity_matches_event(db: DBSession, entity: Entity, event: Event) -> bool:
    if event.subject_entity_id == entity.id:
        return True
    text = " ".join(str(x or "") for x in (event.subject, event.object, event.title, event.headline)).lower()
    return any(name and name.lower() in text for name in entity_names(db, entity))


def reopen_tasks_for_refs(db: DBSession, refs: Iterable[Any], actor_id: Optional[str], reason: str) -> list:
    """Reopen completed tasks whose event or evidence is affected by a correction.

    Conclusions, evidence IDs and outcomes are preserved; only status moves back to open
    with a history entry and an Inbox item for the responsible user. Cancelled tasks are
    never revived.
    """
    from .models import Task, TaskHistory

    normalized = normalize_refs(list(refs or []))
    event_ids = set()
    evidence_ids = set()
    for ref in normalized:
        if ref["type"] == "event":
            event = db.get(Event, ref["id"])
            if event is not None:
                event_ids.add(event.id)
                for eid in db.scalars(select(EventEvidence.evidence_id).where(EventEvidence.event_id == event.id)).all():
                    evidence_ids.add(eid)
        elif ref["type"] == "evidence":
            ev = db.get(Evidence, ref["id"])
            if ev is not None:
                evidence_ids.add(ev.id)
                for eid in db.scalars(select(EventEvidence.event_id).where(EventEvidence.evidence_id == ev.id)).all():
                    event_ids.add(eid)
    reopened = []
    if not event_ids and not evidence_ids:
        return reopened
    for task in db.scalars(select(Task).where(Task.status == "done")).all():
        affected = (task.event_id in event_ids) or bool(set(task.evidence_ids or []) & evidence_ids)
        if not affected:
            continue
        before = {
            "status": task.status,
            "conclusion": task.conclusion,
            "evidenceIds": list(task.evidence_ids or []),
            "outcome": task.outcome,
        }
        task.status = "open"
        task.version = int(task.version or 1) + 1
        task.blocked_reason = None
        db.add(
            TaskHistory(
                task_id=task.id,
                actor_id=actor_id,
                action="reopened_for_correction",
                before=before,
                after={
                    "status": "open",
                    "conclusionPreserved": True,
                    "conclusion": task.conclusion,
                    "evidenceIds": list(task.evidence_ids or []),
                    "outcome": task.outcome,
                },
                reason=reason or "关联内容发生更正，需复核原结论。",
            )
        )
        recipient = task.assignee_id or task.creator_id
        if recipient:
            notify_user(
                db,
                recipient,
                kind="todo",
                title=f"任务需复核：{task.title}"[:500],
                body="关联事件或报告已更正，任务已复开复核，原结论与依据已保留。",
                task_id=task.id,
                event_id=task.event_id,
                dedupe_key=f"task:{task.id}:review:v{task.version}",
                reason={"taskId": task.id, "reason": "correction_review"},
            )
        reopened.append(task)
    return reopened
