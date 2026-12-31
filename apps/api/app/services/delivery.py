from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..db import utcnow
from ..domain import (
    current_revision,
    notify_user,
    pack_source_ids,
    readable_topics,
    source_ids_for_event,
    topics_for_event,
)
from ..models import (
    Channel,
    Delivery,
    DeliveryReceipt,
    Event,
    InboxItem,
    PackSource,
    Preference,
    Rule,
    SourcePack,
    User,
    Watch,
)
from ..policy import can_read, readable_condition, visible_scope_ids
from .rules_engine import (
    condition_matches_summary,
    evaluate_predicate,
    event_document,
    in_quiet_window,
    quiet_resume_time,
    validate_predicate,
)
from . import runtime_policy

SUPPORTED_IN_APP = "in_app"


def _aware(now: Optional[datetime]) -> datetime:
    now = now or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _followed(db: DBSession, user: User, event: Event, topic_ids: set) -> bool:
    for watch in db.scalars(select(Watch).where(Watch.user_id == user.id)).all():
        if watch.target_type == "event" and watch.target_id == event.id:
            return True
        if watch.target_type == "entity" and event.subject_entity_id and watch.target_id == event.subject_entity_id:
            return True
        if watch.target_type == "topic" and watch.target_id in topic_ids:
            return True
    return False


def _reduced(db: DBSession, user: User, event: Event, topics: list) -> bool:
    pref = db.scalar(select(Preference).where(Preference.user_id == user.id))
    if pref is None or not pref.reduced_topics:
        return False
    reduced = set(pref.reduced_topics or [])
    topic_ids = {t.id for t in topics}
    topic_names = {t.name for t in topics}
    return bool(reduced & (topic_ids | topic_names)) or bool(event.subject_entity_id and event.subject_entity_id in reduced) or bool(event.subject in reduced)


def build_event_documents(db: DBSession, user: User, events: Iterable[Event], *, now: Optional[datetime] = None) -> List[dict]:
    """Build rule documents from events the given principal can currently read.

    Callers must pass already-authorized events (for example from readable_condition).
    Empty source packs intentionally contribute no packId, so a rule targeting an empty
    pack matches zero documents and never falls back to all content.
    """
    # Pack mapping for source groups visible to the principal.
    pack_map: Dict[str, List[str]] = {}
    for pack in db.scalars(select(SourcePack).where(SourcePack.enabled == True)).all():  # noqa: E712
        if not can_read(db, user, scope_id=pack.scope_id, classification="internal", object_type="pack", object_id=pack.id):
            continue
        for sid in db.scalars(select(PackSource.source_id).where(PackSource.pack_id == pack.id)).all():
            pack_map.setdefault(sid, []).append(pack.id)
    documents = []
    for event in events:
        if event.status != "active" or event.merged_into_id or event.verification == "withdrawn":
            continue
        topic_rows = topics_for_event(db, user, event)
        topic_ids = [t.id for t in topic_rows]
        source_ids = source_ids_for_event(db, event)
        pack_ids = []
        for sid in source_ids:
            for pid in pack_map.get(sid, []):
                if pid not in pack_ids:
                    pack_ids.append(pid)
        doc = event_document(
            event,
            topic_ids=topic_ids,
            pack_ids=pack_ids,
            source_ids=source_ids,
            reduced=_reduced(db, user, event, topic_rows),
            followed=_followed(db, user, event, set(topic_ids)),
        )
        revision = current_revision(db, event)
        doc.update({
            "title": event.title,
            "headline": event.headline,
            "summary": event.summary or "",
            "rev": event.current_rev,
            "dedupeKey": f"{event.id}:r{event.current_rev}",
            "scopeId": event.scope_id,
            "classification": event.classification,
            "ownerId": event.owner_id,
            "eventRevisionId": revision.id if revision else None,
            "firstPublishedAt": event.first_published_at.isoformat() if event.first_published_at else None,
            "withdrawn": False,
            "suppressed": False,
            "visible": True,
        })
        documents.append(doc)
    return documents


def normalize_destinations(destinations: Any) -> List[dict]:
    result = []
    if destinations is None:
        return result
    if isinstance(destinations, (str, dict)):
        destinations = [destinations]
    if not isinstance(destinations, list):
        return result
    for raw in destinations:
        if isinstance(raw, str):
            result.append({"kind": raw})
        elif isinstance(raw, dict):
            kind = raw.get("kind") or raw.get("type") or raw.get("channel") or "in_app"
            item = dict(raw)
            item["kind"] = str(kind)
            item["channelId"] = raw.get("channelId") or raw.get("channel_id") or raw.get("channel") or None
            item["recipientUserId"] = raw.get("recipientUserId") or raw.get("recipient_user_id") or raw.get("userId") or raw.get("user_id")
            result.append(item)
    return result


def _resolve_channel(db: DBSession, rule: Rule, destination: dict) -> Optional[Channel]:
    channel_id = destination.get("channelId")
    if channel_id:
        channel = db.get(Channel, str(channel_id))
        if channel is None:
            return None
        if destination.get("kind") == "in_app":
            return channel if channel.kind == "in_app" and channel.enabled else None
        return channel
    kind = destination.get("kind") or "in_app"
    channel = db.scalar(
        select(Channel).where(Channel.scope_id == rule.scope_id, Channel.kind == kind, Channel.enabled == True).order_by(Channel.created_at.asc())  # noqa: E712
    )
    if channel is None and kind == "in_app":
        channel = Channel(kind="in_app", name="站内通知", scope_id=rule.scope_id, enabled=True, approved=True, config={"channel": "in_app"})
        db.add(channel)
        db.flush()
    return channel


def _recipients_for_destination(db: DBSession, rule: Rule, destination: dict, channel: Channel) -> List[User]:
    explicit = destination.get("recipientUserId")
    if explicit:
        user = db.get(User, str(explicit))
        return [user] if user is not None and user.status == "active" else []
    channel_scope_id = channel.scope_id or rule.scope_id
    recipients = []
    for user in db.scalars(select(User).where(User.status == "active").order_by(User.created_at.asc())).all():
        try:
            if channel_scope_id in visible_scope_ids(db, user):
                recipients.append(user)
        except Exception:
            continue
    if not recipients and rule.owner_id:
        owner = db.get(User, rule.owner_id)
        if owner is not None and owner.status == "active":
            recipients = [owner]
    return recipients


def _next_morning(now: datetime, tz: str) -> datetime:
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    candidate = datetime.combine(local.date(), time(8, 0), tzinfo=zone)
    if candidate <= local:
        candidate = datetime.combine(local.date() + timedelta(days=1), time(8, 0), tzinfo=zone)
    return candidate.astimezone(timezone.utc)


def _local_date(now: datetime, tz: str) -> str:
    return now.astimezone(ZoneInfo(tz)).date().isoformat()


def _find_digest(db: DBSession, delivery_key: str) -> Optional[Delivery]:
    return db.scalar(select(Delivery).where(Delivery.delivery_key == delivery_key))


def _digest_has_item(db: DBSession, rule_id: str, recipient_id: str, event_id: str, rev: int, channel_id: Optional[str] = None) -> Optional[Delivery]:
    """Return any digest (scheduled, delivered, or cancelled) already covering this revision.

    Dedupe must survive digest delivery and day boundaries: without checking all digest
    states a delivered quiet digest would be followed by an immediate alert, or by another
    digest on the next day when the same event revision is evaluated again.
    """
    rows = db.scalars(
        select(Delivery).where(Delivery.kind == "digest", Delivery.recipient_user_id == recipient_id, Delivery.rule_id == rule_id)
    ).all()
    for row in rows:
        if channel_id is not None and row.channel_id not in (None, channel_id):
            continue
        for item in (row.payload or {}).get("items", []) or []:
            if item.get("eventId") == event_id and int(item.get("eventRevision") or 0) == int(rev):
                return row
    return None


def _event_readable_by_recipient(db: DBSession, user: User, doc: dict) -> bool:
    return can_read(
        db, user, scope_id=doc.get("scopeId") or "", classification=doc.get("classification") or "internal",
        owner_id=doc.get("ownerId"), object_type="event", object_id=doc.get("eventId"),
    )


def _create_inbox_for_delivery(db: DBSession, delivery: Delivery, rule: Rule, recipient: User, doc: dict) -> Optional[InboxItem]:
    revision = current_revision(db, db.get(Event, doc["eventId"])) if db.get(Event, doc["eventId"]) else None
    reason = dict(delivery.reason or {})
    return notify_user(
        db, recipient.id, kind="update", title=doc.get("headline") or doc.get("title") or "订阅更新",
        body=(doc.get("summary") or "")[:2000], event_id=doc.get("eventId"),
        event_revision_id=doc.get("eventRevisionId") or (revision.id if revision else None),
        delivery_id=delivery.id, rule_id=rule.id, dedupe_key=f"delivery:{delivery.id}:{recipient.id}",
        reason={"ruleId": rule.id, "ruleIds": reason.get("ruleIds") or [rule.id], "reasons": reason.get("reasons") or [], "deliveryKey": delivery.delivery_key},
    )


def _merge_delivery_reason(delivery: Delivery, rule: Rule, rule_reasons: list) -> bool:
    reason = dict(delivery.reason or {})
    rule_ids = list(reason.get("ruleIds") or ([reason.get("ruleId")] if reason.get("ruleId") else []))
    changed = False
    if rule.id not in rule_ids:
        rule_ids.append(rule.id)
        changed = True
    reason["ruleIds"] = rule_ids
    reason["ruleId"] = reason.get("ruleId") or rule.id
    entries = list(reason.get("reasons") or [])
    entry = {"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}
    if not any(e.get("ruleId") == rule.id for e in entries):
        entries.append(entry)
        changed = True
    reason["reasons"] = entries
    delivery.reason = reason
    return changed


def _deliver_due_digests(db: DBSession, rule: Rule, now: datetime) -> dict:
    summary = {"deliveredDigests": 0, "cancelledDigests": 0, "inboxCreated": 0}
    due = db.scalars(
        select(Delivery).where(
            Delivery.rule_id == rule.id, Delivery.kind == "digest", Delivery.state == "scheduled",
            Delivery.scheduled_for.isnot(None), Delivery.scheduled_for <= now,
        )
    ).all()
    for delivery in due:
        recipient = db.get(User, delivery.recipient_user_id) if delivery.recipient_user_id else None
        channel = db.get(Channel, delivery.channel_id) if delivery.channel_id else None
        payload = dict(delivery.payload or {})
        items = list(payload.get("items") or [])
        accessible = []
        for item in items:
            if recipient is None or recipient.status != "active":
                continue
            doc = {
                "eventId": item.get("eventId"), "scopeId": item.get("scopeId"), "classification": item.get("classification"),
                "ownerId": item.get("ownerId"),
            }
            event = db.get(Event, item.get("eventId")) if item.get("eventId") else None
            if event is None or event.verification == "withdrawn" or event.merged_into_id:
                continue
            doc.update({"scopeId": event.scope_id, "classification": event.classification, "ownerId": event.owner_id})
            if not _event_readable_by_recipient(db, recipient, doc):
                continue
            accessible.append(item)
        if recipient is None or recipient.status != "active" or channel is None or channel.kind != "in_app" or not accessible:
            delivery.state = "cancelled"
            delivery.last_error = "收件人或内容授权已变化，摘要取消发送。"
            summary["cancelledDigests"] += 1
            continue
        payload["items"] = accessible
        delivery.payload = payload
        delivery.state = "delivered"
        delivery.delivered_at = now
        delivery.attempt_count = int(delivery.attempt_count or 0) + 1
        delivery.next_attempt_at = None
        delivery.last_error = None
        db.add(DeliveryReceipt(delivery_id=delivery.id, state="delivered", receipt={"channel": "in_app", "mock": True, "digest": True, "itemCount": len(accessible)}))
        headlines = [str(i.get("headline") or i.get("title") or "更新") for i in accessible]
        notify_user(
            db, recipient.id, kind="update", title=f"{rule.name} 摘要（{len(accessible)} 条更新）",
            body="\n".join(f"- {h}" for h in headlines)[:2000],
            delivery_id=delivery.id, rule_id=rule.id, dedupe_key=f"delivery:{delivery.id}:{recipient.id}",
            reason={"ruleId": rule.id, "ruleIds": (delivery.reason or {}).get("ruleIds") or [rule.id], "digest": True, "itemCount": len(accessible)},
        )
        summary["deliveredDigests"] += 1
        summary["inboxCreated"] += 1
    return summary


def evaluate_rule_for_events(
    db: DBSession,
    rule: Rule,
    documents: Iterable[dict],
    *,
    now: Optional[datetime] = None,
    actor_id: Optional[str] = None,
    commit: bool = True,
) -> dict:
    """Evaluate a rule over already-authorized documents and persist deduped delivery/inbox rows.

    - Immediate in-app hits become delivered deliveries + InboxItems.
    - Quiet-window hits and daily-limit overflow are merged into one scheduled digest per
      recipient/rule/day/channel and only become InboxItems when due (at flush time access is
      checked again; unauthorized items are dropped and never counted or titled).
    - Unique delivery keys dedupe repeated worker consumption and multiple rules hitting the same
      event revision/recipient/channel; overlapping rules append their ruleId/reasons.
    - External destinations that are enabled, approved and covered by the effective
      outbound policy create pending/scheduled deliveries for the worker adapter;
      all other external destinations are skipped and counted in ``externalSkipped``.
      This evaluator itself never performs network I/O.
    """
    validate_predicate(rule.predicate or {})
    now = _aware(now)
    timezone_name = rule.timezone or "Asia/Shanghai"
    try:
        ZoneInfo(timezone_name)
    except Exception:
        timezone_name = "Asia/Shanghai"
    quiet = rule.quiet or {}
    daily_limit = int(rule.daily_limit if rule.daily_limit is not None else 10)
    docs = list(documents)
    summary: dict = {
        "ruleId": rule.id,
        "ruleName": rule.name,
        "now": now.isoformat(),
        "matched": 0,
        "immediate": 0,
        "deferred": 0,
        "digest": 0,
        "suppressed": 0,
        "deduplicated": 0,
        "delivered": 0,
        "scheduled": 0,
        "inboxCreated": 0,
        "deliveryIds": [],
        "reasons": {},
        "externalSkipped": 0,
        "externalScheduled": 0,
    }
    if not getattr(rule, "enabled", False) or getattr(rule, "status", "enabled") in ("archived",):
        # Draft/paused/disabled/unsubscribed rules never emit or flush deliveries.
        summary.update({"skipped": True, "skipReason": "rule_disabled", "enabled": False})
        if commit:
            db.commit()
        return summary
    summary.update(_deliver_due_digests(db, rule, now))

    def bump(reason: str, count: int = 1) -> None:
        summary["reasons"][reason] = summary["reasons"].get(reason, 0) + count

    # Stable order: important/new events first so daily-limit overflow is deterministic.
    docs.sort(key=lambda d: (-float(d.get("score") or 0), str(d.get("firstPublishedAt") or ""), str(d.get("eventId") or "")))

    # Resolve destinations to (channel, recipients) pairs once.
    channel_recipients: List[tuple] = []
    external_allowed = runtime_policy.external_delivery_status(db)["enabled"]
    for destination in normalize_destinations(rule.destinations):
        kind = destination.get("kind") or "in_app"
        channel = _resolve_channel(db, rule, destination)
        if kind == "in_app":
            if channel is None or channel.kind != "in_app" or not channel.enabled:
                bump("channel_unavailable")
                continue
            recipients = _recipients_for_destination(db, rule, destination, channel)
        else:
            if (
                channel is None or channel.kind != kind or not channel.enabled
                or not channel.approved or not external_allowed
            ):
                summary["externalSkipped"] += 1
                bump("external_not_sent")
                continue
            if destination.get("recipientUserId"):
                recipients = _recipients_for_destination(db, rule, destination, channel)
            else:
                # External destinations are channel/group targets; use the rule owner for
                # authorization/tracking instead of fanning out one send per scope member.
                owner = db.get(User, rule.owner_id) if rule.owner_id else None
                recipients = [owner] if owner is not None and owner.status == "active" else []
        if not recipients:
            bump("no_recipient")
        for recipient in recipients:
            pair = (channel, recipient)
            if all(pair[0].id != c.id or pair[1].id != r.id for c, r in channel_recipients):
                channel_recipients.append(pair)

    local_day = _local_date(now, timezone_name)

    for doc in docs:
        if not evaluate_predicate(rule.predicate or {}, doc):
            continue
        summary["matched"] += 1
        event_id = doc.get("eventId")
        rev = int(doc.get("rev") or 1)
        rule_reasons = condition_matches_summary(rule.predicate or {}, doc)
        dedupe_key = doc.get("dedupeKey") or f"{event_id}:r{rev}"
        for channel, recipient in channel_recipients:
            alert_key = f"event:{event_id}:r{rev}:{recipient.id}:{channel.id}:alert"
            existing_alert = db.scalar(select(Delivery).where(Delivery.delivery_key == alert_key))
            if existing_alert is not None:
                _merge_delivery_reason(existing_alert, rule, rule_reasons)
                summary["deduplicated"] += 1
                continue
            if not _event_readable_by_recipient(db, recipient, doc):
                summary["suppressed"] += 1
                bump("no_access")
                continue
            existing_digest = _digest_has_item(db, rule.id, recipient.id, event_id, rev, channel.id)
            if existing_digest is not None:
                _merge_delivery_reason(existing_digest, rule, rule_reasons)
                summary["deduplicated"] += 1
                continue
            if doc.get("suppressed") or doc.get("withdrawn") or doc.get("visible") is False:
                summary["suppressed"] += 1
                bump("content_suppressed")
                continue

            # Quiet hours -> scheduled digest (one per recipient/rule/day/channel).
            if in_quiet_window(now, quiet, timezone_name):
                resume = quiet_resume_time(now, quiet, timezone_name)
                if channel.kind != "in_app":
                    delivery = Delivery(
                        delivery_key=alert_key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                        event_id=event_id, event_revision_id=doc.get("eventRevisionId"), event_rev=rev,
                        mode="event", kind="alert", state="scheduled", scheduled_for=resume,
                        created_at=now, updated_at=now, attempt_count=0,
                        reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "eventId": event_id, "eventRevision": rev, "recipientId": recipient.id, "quietDeferred": True},
                        payload={
                            "eventId": event_id, "eventRevision": rev, "title": doc.get("title") or doc.get("headline"),
                            "headline": doc.get("headline") or doc.get("title"), "summary": (doc.get("summary") or "")[:1000],
                            "recipientUserId": recipient.id, "channelId": channel.id, "ruleId": rule.id,
                        },
                    )
                    db.add(delivery)
                    db.flush()
                    summary["deliveryIds"].append(delivery.id)
                    summary["deferred"] += 1
                    summary["scheduled"] += 1
                    summary["externalScheduled"] += 1
                    continue
                key = f"digest:{rule.id}:{recipient.id}:{channel.id}:{local_day}:quiet"
                digest = _find_digest(db, key)
                item = {
                    "eventId": event_id, "eventRevision": rev, "eventRevisionId": doc.get("eventRevisionId"),
                    "title": doc.get("title") or doc.get("headline"), "headline": doc.get("headline") or doc.get("title"),
                    "summary": (doc.get("summary") or "")[:500], "dedupeKey": dedupe_key,
                    "scopeId": doc.get("scopeId"), "classification": doc.get("classification"), "ownerId": doc.get("ownerId"),
                    "ruleId": rule.id,
                }
                if digest is None:
                    digest = Delivery(
                        delivery_key=key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                        mode="event", kind="digest", state="scheduled", scheduled_for=resume,
                        created_at=now, updated_at=now,
                        reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "digestReason": "quiet"},
                        payload={"items": [item], "ruleId": rule.id, "ruleIds": [rule.id], "recipientId": recipient.id, "channelId": channel.id, "digestReason": "quiet"},
                    )
                    db.add(digest)
                    db.flush()
                    summary["deliveryIds"].append(digest.id)
                else:
                    payload = dict(digest.payload or {})
                    items = list(payload.get("items") or [])
                    if not any(i.get("eventId") == event_id and int(i.get("eventRevision") or 0) == rev for i in items):
                        items.append(item)
                    payload["items"] = items
                    digest.payload = payload
                    digest.scheduled_for = resume or digest.scheduled_for
                    _merge_delivery_reason(digest, rule, rule_reasons)
                summary["deferred"] += 1
                summary["scheduled"] += 1
                continue

            # Daily immediate limit (per rule + recipient + local day).
            local_zone = ZoneInfo(timezone_name)
            day_start_local = datetime.combine(now.astimezone(local_zone).date(), time(0, 0), tzinfo=local_zone)
            day_start_utc = day_start_local.astimezone(timezone.utc)
            today_alerts = db.scalars(
                select(Delivery).where(
                    Delivery.rule_id == rule.id, Delivery.recipient_user_id == recipient.id, Delivery.kind == "alert",
                    Delivery.state.in_(["pending", "delivered", "sending", "scheduled", "retry_wait"]),
                    Delivery.created_at >= day_start_utc,
                )
            ).all()
            if len(today_alerts) >= daily_limit:
                schedule_at = _next_morning(now, timezone_name)
                if channel.kind != "in_app":
                    delivery = Delivery(
                        delivery_key=alert_key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                        event_id=event_id, event_revision_id=doc.get("eventRevisionId"), event_rev=rev,
                        mode="event", kind="alert", state="scheduled", scheduled_for=schedule_at,
                        created_at=now, updated_at=now, attempt_count=0,
                        reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "eventId": event_id, "eventRevision": rev, "recipientId": recipient.id, "dailyLimitDeferred": True},
                        payload={
                            "eventId": event_id, "eventRevision": rev, "title": doc.get("title") or doc.get("headline"),
                            "headline": doc.get("headline") or doc.get("title"), "summary": (doc.get("summary") or "")[:1000],
                            "recipientUserId": recipient.id, "channelId": channel.id, "ruleId": rule.id,
                        },
                    )
                    db.add(delivery)
                    db.flush()
                    summary["deliveryIds"].append(delivery.id)
                    summary["digest"] += 1
                    summary["scheduled"] += 1
                    summary["externalScheduled"] += 1
                    bump("daily_limit")
                    continue
                key = f"digest:{rule.id}:{recipient.id}:{channel.id}:{local_day}:limit"
                digest = _find_digest(db, key)
                item = {
                    "eventId": event_id, "eventRevision": rev, "eventRevisionId": doc.get("eventRevisionId"),
                    "title": doc.get("title") or doc.get("headline"), "headline": doc.get("headline") or doc.get("title"),
                    "summary": (doc.get("summary") or "")[:500], "dedupeKey": dedupe_key,
                    "scopeId": doc.get("scopeId"), "classification": doc.get("classification"), "ownerId": doc.get("ownerId"),
                    "ruleId": rule.id,
                }
                if digest is None:
                    digest = Delivery(
                        delivery_key=key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                        mode="event", kind="digest", state="scheduled", scheduled_for=schedule_at,
                        created_at=now, updated_at=now,
                        reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "digestReason": "daily_limit"},
                        payload={"items": [item], "ruleId": rule.id, "ruleIds": [rule.id], "recipientId": recipient.id, "channelId": channel.id, "digestReason": "daily_limit"},
                    )
                    db.add(digest)
                    db.flush()
                    summary["deliveryIds"].append(digest.id)
                else:
                    payload = dict(digest.payload or {})
                    items = list(payload.get("items") or [])
                    if not any(i.get("eventId") == event_id and int(i.get("eventRevision") or 0) == rev for i in items):
                        items.append(item)
                    payload["items"] = items
                    digest.payload = payload
                    _merge_delivery_reason(digest, rule, rule_reasons)
                summary["digest"] += 1
                summary["scheduled"] += 1
                bump("daily_limit")
                continue

            # Immediate delivery: in-app is delivered locally; external channels are queued
            # as pending deliveries for the worker adapter with pre-send reauthorization.
            if channel.kind != "in_app":
                delivery = Delivery(
                    delivery_key=alert_key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                    event_id=event_id, event_revision_id=doc.get("eventRevisionId"), event_rev=rev,
                    mode="event", kind="alert", state="pending", scheduled_for=now,
                    created_at=now, updated_at=now, attempt_count=0,
                    reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "eventId": event_id, "eventRevision": rev, "recipientId": recipient.id},
                    payload={
                        "eventId": event_id, "eventRevision": rev, "title": doc.get("title") or doc.get("headline"),
                        "headline": doc.get("headline") or doc.get("title"), "summary": (doc.get("summary") or "")[:1000],
                        "recipientUserId": recipient.id, "channelId": channel.id, "ruleId": rule.id,
                    },
                )
                db.add(delivery)
                db.flush()
                summary["deliveryIds"].append(delivery.id)
                summary["immediate"] += 1
                summary["externalScheduled"] += 1
                continue
            delivery = Delivery(
                delivery_key=alert_key, rule_id=rule.id, channel_id=channel.id, recipient_user_id=recipient.id,
                event_id=event_id, event_revision_id=doc.get("eventRevisionId"), event_rev=rev,
                mode="event", kind="alert", state="delivered", delivered_at=now, scheduled_for=now,
                created_at=now, updated_at=now,
                attempt_count=1,
                reason={"ruleId": rule.id, "ruleIds": [rule.id], "reasons": [{"ruleId": rule.id, "ruleName": rule.name, "matched": rule_reasons}], "eventId": event_id, "eventRevision": rev, "recipientId": recipient.id},
                payload={
                    "eventId": event_id, "eventRevision": rev, "title": doc.get("title") or doc.get("headline"),
                    "headline": doc.get("headline") or doc.get("title"), "summary": (doc.get("summary") or "")[:1000],
                    "recipientUserId": recipient.id, "channelId": channel.id, "ruleId": rule.id,
                },
            )
            db.add(delivery)
            db.flush()
            db.add(DeliveryReceipt(delivery_id=delivery.id, state="delivered", receipt={"channel": "in_app", "mock": True, "deliveredAt": now.isoformat()}))
            _create_inbox_for_delivery(db, delivery, rule, recipient, doc)
            summary["deliveryIds"].append(delivery.id)
            summary["immediate"] += 1
            summary["delivered"] += 1
            summary["inboxCreated"] += 1

    if commit:
        db.commit()
    else:
        db.flush()
    return summary


def evaluate_rule_for_events_with_commit(db: DBSession, rule: Rule, documents: Iterable[dict], **kwargs) -> dict:
    return evaluate_rule_for_events(db, rule, documents, **kwargs)
