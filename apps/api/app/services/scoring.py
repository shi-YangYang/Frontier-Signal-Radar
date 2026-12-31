from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

SCORING_VERSION = "v1"

CHANGE_WEIGHT = {
    "price_change": 1.0,
    "shutdown": 1.0,
    "official_release": 1.0,
    "major_research": 0.7,
    "integration": 0.7,
    "opinion": 0.3,
    "ranking": 0.3,
}


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def score_evidence_quality(evidence: Iterable[dict]) -> float:
    """E: primary/2 independent reliable sources=1; one traceable secondary=0.6; unknown=0.2; conflict cap=0.4."""
    items = list(evidence)
    if any(item.get("conflict") or item.get("stance") == "dispute" for item in items):
        return 0.4
    origins = {item.get("origin_family") or item.get("id") for item in items if item.get("status", "active") == "active"}
    if len(origins) >= 2:
        return 1.0
    if len(origins) == 1:
        item = next((i for i in items if i.get("origin_family") or i.get("id")), {})
        if item.get("primary", False):
            # A primary official document is sufficient for full evidence quality (E=1).
            return 1.0
        if item.get("rights") in ("licensed_full", "excerpt") and (item.get("quote") or item.get("locator")):
            return 0.6
        return 0.2
    return 0.2


def score_importance(
    *,
    evidence_quality: float,
    change_type: str,
    novelty: float,
    hours_since_change: float,
    conflict: bool = False,
) -> tuple[int, dict]:
    e = clamp(evidence_quality)
    if conflict:
        e = min(e, 0.4)
    d = CHANGE_WEIGHT.get(change_type, 0.3)
    n = clamp(novelty)
    t = 2 ** (-max(0.0, hours_since_change) / 48.0)
    raw = 100 * (0.35 * e + 0.30 * d + 0.20 * n + 0.15 * t)
    score = int(round(raw))
    return max(0, min(100, score)), {
        "E": round(e, 4),
        "D": round(d, 4),
        "N": round(n, 4),
        "T": round(t, 4),
        "scoringVersion": SCORING_VERSION,
    }


def score_personal(
    *,
    importance: float,
    follows: bool,
    profile_match: bool,
    reduced: bool,
) -> int:
    value = 0.6 * importance + (25 if follows else 0) + (15 if profile_match else 0) - (20 if reduced else 0)
    return int(round(max(0, min(100, value))))


def title_tokens(title: str) -> set[str]:
    text = title.lower()
    words = set(re.findall(r"[a-z0-9]+", text))
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    words.update(cjk)
    words.update("".join(pair) for pair in zip(cjk, cjk[1:]))
    return words


def title_similarity(a: str, b: str) -> float:
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def match_score(
    *,
    subject_match: bool,
    action_object_match: bool,
    hours_apart: Optional[float],
    title_a: str,
    title_b: str,
) -> float:
    """M = 0.35*subject + 0.25*action/object + 0.20*time(near 72h) + 0.20*title Jaccard."""
    time_part = 0.0 if hours_apart is None else max(0.0, 1.0 - abs(hours_apart) / 72.0)
    return round(
        0.35 * (1.0 if subject_match else 0.0)
        + 0.25 * (1.0 if action_object_match else 0.0)
        + 0.20 * time_part
        + 0.20 * title_similarity(title_a, title_b),
        4,
    )


def merge_decision(
    score: float,
    *,
    explicit_same_announcement: bool = False,
    hard_conflict: bool = False,
    candidate_count: int = 1,
) -> str:
    if hard_conflict:
        return "new_event"
    if candidate_count > 1 and score >= 0.7:
        return "manual_review"
    if explicit_same_announcement or score >= 0.90:
        return "auto_merge"
    if score >= 0.70:
        return "manual_review"
    return "new_event"


def change_rate(current: int, previous: int) -> dict:
    if current == 0 and previous == 0:
        return {"status": "no_change", "value": 0.0, "label": "无变化"}
    if previous == 0 and current > 0:
        return {"status": "new", "value": None, "label": "新增"}
    if 0 < previous < 5:
        return {"status": "insufficient_sample", "value": None, "label": "样本不足"}
    value = (current - previous) / previous
    return {"status": "ok", "value": round(value, 4), "label": f"{value * 100:+.0f}%"}


def is_acceleration(current: int, previous: int, origins: int, coverage_ok: bool) -> bool:
    if not coverage_ok or current < 10 or previous < 5 or origins < 3:
        return False
    return (current - previous) / previous >= 0.5


def day_bucket(event_dt: Optional[datetime], tz: str, fallback: datetime) -> date:
    moment = event_dt or fallback
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ZoneInfo(tz)).date()


def compute_trend(
    events: Iterable[dict],
    *,
    window_days: int = 7,
    tz: str = "Asia/Shanghai",
    as_of: Optional[datetime] = None,
    coverage: Optional[float] = None,
) -> dict:
    """Compute comparable complete-day windows ending yesterday, with current day separate.

    Each event dict needs theme(s), first_published_at, origin_family, optional withdrawn.
    """
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_now = now.astimezone(ZoneInfo(tz))
    today = local_now.date()
    current_end = today
    current_start = today - timedelta(days=window_days)
    previous_start = current_start - timedelta(days=window_days)
    filtered = [e for e in events if not e.get("withdrawn") and e.get("first_published_at")]
    # Dedupe by event id (caller passes one dict per event)
    seen = set()
    unique = []
    for e in filtered:
        key = e.get("id") or id(e)
        if key in seen:
            continue
        seen.add(key)
        unique.append(e)
    topics: dict[str, dict] = {}
    for event in unique:
        for theme in event.get("themes") or ["未分类"]:
            bucket = topics.setdefault(theme, {"current": [], "previous": [], "today": []})
            day = day_bucket(event.get("first_published_at"), tz, now)
            if current_start <= day < current_end:
                bucket["current"].append(event)
            elif previous_start <= day < current_start:
                bucket["previous"].append(event)
            elif day == today:
                bucket["today"].append(event)
    coverage_val = 1.0 if coverage is None else max(0.0, min(1.0, coverage))
    coverage_ok = coverage_val >= 0.8
    result_topics = []
    total_current = len({e.get("id") for e in unique if current_start <= day_bucket(e.get("first_published_at"), tz, now) < current_end})
    total_previous = len({e.get("id") for e in unique if previous_start <= day_bucket(e.get("first_published_at"), tz, now) < current_start})
    for theme, bucket in topics.items():
        current_ids = {e.get("id") for e in bucket["current"]}
        previous_ids = {e.get("id") for e in bucket["previous"]}
        current = len(current_ids)
        previous = len(previous_ids)
        origins = len({e.get("origin_family") or e.get("id") for e in bucket["current"]})
        rate = change_rate(current, previous)
        if not coverage_ok:
            rate = {"status": "coverage_insufficient", "value": None, "label": "覆盖不足"}
        result_topics.append({
            "theme": theme,
            "current": current,
            "previous": previous,
            "today": len({e.get("id") for e in bucket["today"]}),
            "independentOrigins": origins,
            "change": rate,
            "coverage": round(coverage_val, 4),
            "acceleration": is_acceleration(current, previous, origins, coverage_ok),
            "eventIds": sorted(current_ids),
        })
    result_topics.sort(key=lambda item: (item["current"], item["theme"]), reverse=True)
    total_rate = change_rate(total_current, total_previous)
    if not coverage_ok:
        total_rate = {"status": "coverage_insufficient", "value": None, "label": "覆盖不足"}
    return {
        "windowDays": window_days,
        "timezone": tz,
        "asOf": now.isoformat(),
        "currentStart": current_start.isoformat(),
        "currentEnd": current_end.isoformat(),
        "previousStart": previous_start.isoformat(),
        "currentTotal": total_current,
        "previousTotal": total_previous,
        "totalChange": total_rate,
        "coverage": round(coverage_val, 4),
        "coverageOk": coverage_ok,
        "topics": result_topics,
        "scoringVersion": SCORING_VERSION,
        "policyVersion": "v1",
    }
