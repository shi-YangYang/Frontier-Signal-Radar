from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

ALLOWED_FIELDS = {
    "entityId",
    "topicId",
    "sourceId",
    "packId",
    "action",
    "score",
    "verification",
    "lang",
    "keyword",
}
ALLOWED_OPS = {"eq", "in", "gte", "lte", "contains"}
MAX_DEPTH = 3
MAX_CONDITIONS = 30


class RuleValidationError(ValueError):
    pass


def validate_predicate(predicate: Any, depth: int = 1, counter: Optional[list] = None) -> None:
    if counter is None:
        counter = [0]
    if depth > MAX_DEPTH:
        raise RuleValidationError("条件嵌套不能超过 3 层。")
    if not isinstance(predicate, dict):
        raise RuleValidationError("predicate 必须是对象。")
    allowed_keys = {"all", "any", "exclude", "field", "op", "value"}
    if any(k not in allowed_keys for k in predicate):
        raise RuleValidationError("predicate 包含不支持的字段。")
    for group in ("all", "any", "exclude"):
        if group in predicate:
            items = predicate[group]
            if not isinstance(items, list) or not items:
                raise RuleValidationError(f"{group} 必须是非空数组。")
            for item in items:
                validate_predicate(item, depth + 1, counter)
    if "field" in predicate or "op" in predicate or "value" in predicate:
        counter[0] += 1
        if counter[0] > MAX_CONDITIONS:
            raise RuleValidationError("每条规则最多 30 个条件。")
        field = predicate.get("field")
        op = predicate.get("op")
        if field not in ALLOWED_FIELDS:
            raise RuleValidationError(f"不支持的规则字段：{field}")
        if op not in ALLOWED_OPS:
            raise RuleValidationError(f"不支持的操作符：{op}")
        if "value" not in predicate:
            raise RuleValidationError("条件缺少 value。")
        value = predicate["value"]
        if op == "in" and not isinstance(value, list):
            raise RuleValidationError("in 操作符的 value 必须是数组。")
        if op in ("gte", "lte") and not isinstance(value, (int, float)):
            raise RuleValidationError(f"{op} 操作符的 value 必须是数字。")
    if "all" not in predicate and "any" not in predicate and "field" not in predicate:
        raise RuleValidationError("predicate 必须包含条件或 all/any 组。")


def _values(doc: dict, field: str) -> list:
    raw = doc.get(field)
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    return [raw]


def _condition_matches(condition: dict, doc: dict) -> bool:
    field, op, target = condition["field"], condition["op"], condition["value"]
    values = _values(doc, field)
    if op == "eq":
        return any(v == target for v in values)
    if op == "in":
        return any(v in target for v in values) or any(t in values for t in target)
    if op == "gte":
        return any(isinstance(v, (int, float)) and v >= target for v in values)
    if op == "lte":
        return any(isinstance(v, (int, float)) and v <= target for v in values)
    if op == "contains":
        needle = str(target).lower()
        if field == "keyword":
            text = str(doc.get("text") or doc.get("keyword") or "").lower()
            return needle in text
        return any(needle in str(v).lower() for v in values)
    return False


def evaluate_predicate(predicate: dict, doc: dict) -> bool:
    if "exclude" in predicate and any(evaluate_predicate(p, doc) for p in predicate["exclude"]):
        return False
    if "all" in predicate and not all(evaluate_predicate(p, doc) for p in predicate["all"]):
        return False
    if "any" in predicate and not any(evaluate_predicate(p, doc) for p in predicate["any"]):
        return False
    if "field" in predicate and not _condition_matches(predicate, doc):
        return False
    return True


def condition_matches_summary(predicate: dict, doc: dict) -> list[dict]:
    hits = []
    for group in ("all", "any"):
        for item in predicate.get(group, []):
            if "field" in item:
                hits.append({"field": item["field"], "matched": _condition_matches(item, doc)})
            else:
                hits.append({"field": "group", "matched": evaluate_predicate(item, doc)})
    if "field" in predicate:
        hits.append({"field": predicate["field"], "matched": _condition_matches(predicate, doc)})
    return hits


def parse_hhmm(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def in_quiet_window(now: datetime, quiet: Optional[dict], tz: str) -> bool:
    if not quiet or not quiet.get("from") or not quiet.get("to"):
        return False
    local = now.astimezone(ZoneInfo(tz))
    start = parse_hhmm(quiet["from"])
    end = parse_hhmm(quiet["to"])
    current = local.time()
    if start == end:
        return False
    if start < end:
        return start <= current < end
    return current >= start or current < end


def quiet_resume_time(now: datetime, quiet: Optional[dict], tz: str) -> Optional[datetime]:
    if not quiet or not in_quiet_window(now, quiet, tz):
        return None
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    end = parse_hhmm(quiet["to"])
    candidate = datetime.combine(local.date(), end, tzinfo=zone)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def event_document(event: Any, *, topic_ids: Optional[list] = None, pack_ids: Optional[list] = None, source_ids: Optional[list] = None, reduced: bool = False, followed: bool = False) -> dict:
    return {
        "eventId": getattr(event, "id", None),
        "entityId": getattr(event, "subject_entity_id", None) or getattr(event, "subject", None),
        "topicId": topic_ids or [],
        "sourceId": source_ids or [],
        "packId": pack_ids or [],
        "action": getattr(event, "action", None),
        "score": getattr(event, "score", 0),
        "verification": getattr(event, "verification", "pending"),
        "lang": "zh",
        "text": f"{getattr(event, 'title', '')} {getattr(event, 'summary', '')}",
        "reduced": reduced,
        "followed": followed,
    }


def preview_rule(
    *,
    rule: dict,
    documents: Iterable[dict],
    now: Optional[datetime] = None,
    already_sent_keys: Optional[set] = None,
) -> dict:
    """Pure, side-effect-free replay matching the online decision order."""
    validate_predicate(rule.get("predicate") or {})
    now = now or datetime.now(timezone.utc)
    tz = rule.get("timezone") or "Asia/Shanghai"
    quiet = rule.get("quiet") or {}
    daily_limit = rule.get("daily_limit") if rule.get("daily_limit") is not None else rule.get("dailyLimit", 10)
    sent = already_sent_keys or set()
    matched = immediate = deferred = suppressed = 0
    reasons: dict[str, int] = {}
    samples: list[dict] = []
    immediate_count = 0

    def bump(reason: str) -> None:
        nonlocal suppressed
        suppressed += 1
        reasons[reason] = reasons.get(reason, 0) + 1

    for doc in documents:
        if doc.get("visible") is False or doc.get("reduced"):
            if doc.get("visible") is False:
                continue
        if not evaluate_predicate(rule.get("predicate") or {}, doc):
            continue
        matched += 1
        dedupe_key = doc.get("dedupeKey") or f"{doc.get('eventId') or doc.get('postId')}:{doc.get('rev', 1)}"
        if dedupe_key in sent:
            bump("alreadySent")
            continue
        if doc.get("suppressed") or doc.get("withdrawn"):
            bump("content_suppressed")
            continue
        if in_quiet_window(now, quiet, tz):
            deferred += 1
            continue
        if immediate_count >= int(daily_limit):
            bump("daily_limit")
            continue
        immediate_count += 1
        immediate += 1
        if len(samples) < 5:
            samples.append({
                "eventId": doc.get("eventId"),
                "title": doc.get("title") or doc.get("text", "")[:80],
                "reasons": condition_matches_summary(rule.get("predicate") or {}, doc),
                "deliveryAt": now.isoformat(),
            })
    return {
        "matched": matched,
        "immediate": immediate,
        "deferred": deferred,
        "suppressed": suppressed,
        "reasons": reasons,
        "sent": 0,
        "samples": samples,
        "timezone": tz,
        "quiet": quiet,
        "computedAt": now.isoformat(),
        "nextDeferredAt": (
            quiet_resume_time(now, quiet, tz).isoformat() if deferred and quiet_resume_time(now, quiet, tz) else None
        ),
    }
