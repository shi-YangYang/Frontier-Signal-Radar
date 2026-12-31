from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.orm import Session as DBSession

from ..models import Entity, EntityAlias, Event, EventEvidence, EventRevision, Evidence, Post, PostRevision, Report, ReportEdition, Source, Task, Topic, User
from ..policy import can_read, readable_condition

FIELD_ALIASES = {"source", "entity", "topic", "lang", "after", "before"}
TOKEN_RE = re.compile(r'"([^"]+)"|(-?)([^\s]+)')


class QueryError(ValueError):
    def __init__(self, message: str, position: int = 0):
        super().__init__(message)
        self.message = message
        self.position = position


def parse_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception as exc:
        raise QueryError(f"无效日期：{value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9][a-z0-9._-]*", lowered)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", lowered)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", lowered)
    tokens = set(latin) | set(cjk_runs)
    tokens.update(cjk_chars)
    for run in cjk_runs:
        tokens.update("".join(pair) for pair in zip(run, run[1:]))
    return sorted(tokens)


def parse_query(raw: str) -> dict:
    text = (raw or "").strip()
    parsed: dict[str, Any] = {
        "raw": text,
        "terms": [],
        "phrases": [],
        "exclude": [],
        "filters": {},
    }
    if not text:
        return parsed
    if text.count('"') % 2 == 1:
        raise QueryError("短语引号未闭合。", text.rfind('"'))
    pos = 0
    for match in TOKEN_RE.finditer(text):
        pos = match.start()
        phrase, neg, token = match.group(1), match.group(2), match.group(3)
        if phrase is not None:
            if neg:
                parsed["exclude"].append(phrase.lower())
            else:
                parsed["phrases"].append(phrase.lower())
            continue
        if neg and token == "":
            raise QueryError("排除符号后缺少关键词。", match.start())
        if ":" in token and not token.startswith("http"):
            field, _, value = token.partition(":")
            if field in FIELD_ALIASES:
                if not value:
                    raise QueryError(f"字段 {field} 缺少值。", pos)
                if field in ("after", "before"):
                    try:
                        parse_datetime(value)
                    except QueryError:
                        raise QueryError(f"字段 {field} 的日期无效：{value}", pos)
                parsed["filters"].setdefault(field, []).append(value)
                continue
            if field and re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", field):
                raise QueryError(f"不支持的字段：{field}", pos)
        if token.upper() == "OR":
            raise QueryError("不支持 OR 操作符，请使用字段或空格交集。", pos)
        if neg:
            parsed["exclude"].append(token.lower())
        else:
            parsed["terms"].append(token.lower())
    used = sum(len(v) for v in parsed["filters"].values()) + len(parsed["terms"]) + len(parsed["phrases"]) + len(parsed["exclude"])
    if used == 0:
        raise QueryError("查询语句为空。", 0)
    return parsed


def describe_query(parsed: dict) -> list[str]:
    labels = [f"包含：{t}" for t in parsed["terms"]]
    labels += [f'短语："{t}"' for t in parsed["phrases"]]
    labels += [f"排除：-{t}" for t in parsed["exclude"]]
    for field, values in parsed["filters"].items():
        labels.append(f"{field}：{' / '.join(values)}")
    return labels


def _match_text(text: str, parsed: dict) -> bool:
    lowered = text.lower()
    for term in parsed["terms"]:
        if term not in lowered:
            return False
    for phrase in parsed["phrases"]:
        if phrase not in lowered:
            return False
    for excluded in parsed["exclude"]:
        if excluded in lowered:
            return False
    return True


def _like_contains(value: str) -> str:
    escaped = str(value).lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _event_visible_text(event: Event, chunk_text: str) -> str:
    # Events only expose approved summary/content (never link_only raw content).
    return f"{event.title} {event.headline} {event.summary} {chunk_text}"


def search_workspace(
    db: DBSession,
    user: User,
    raw_query: str,
    *,
    filters: Optional[dict] = None,
    sort: str = "relevance",
    limit: int = 30,
    offset: int = 0,
) -> dict:
    parsed = parse_query(raw_query)
    merged_filters = dict(parsed["filters"])
    for k, v in (filters or {}).items():
        if v is not None and v != "":
            merged_filters.setdefault(k, []).append(v) if isinstance(merged_filters.get(k), list) else merged_filters.__setitem__(k, [v])

    def first(name: str) -> Optional[str]:
        vals = merged_filters.get(name)
        return vals[0] if vals else None

    after = parse_datetime(first("after")) if first("after") else None
    before = parse_datetime(first("before")) if first("before") else None
    if after and before and after >= before:
        raise QueryError("after 必须早于 before。")

    def values(name: str) -> list:
        return [str(v) for v in (merged_filters.get(name) or []) if str(v).strip()]

    entity_values = values("entity")
    topic_values = values("topic")
    source_values = values("source")
    lang_values = [v.lower() for v in values("lang")]

    # Resolve field filters to IDs where possible, honouring the caller's read permissions.
    entity_lookup: dict = {}
    for ent in db.scalars(select(Entity).where(readable_condition(Entity, db, user))).all():
        entity_lookup[ent.id.lower()] = ent.id
        entity_lookup[ent.canonical_name.lower()] = ent.id
        for alias in db.scalars(select(EntityAlias.alias).where(EntityAlias.entity_id == ent.id)).all():
            entity_lookup[alias.lower()] = ent.id
    topic_lookup: dict = {}
    for topic in db.scalars(select(Topic).where(readable_condition(Topic, db, user))).all():
        topic_lookup[topic.id.lower()] = topic
        topic_lookup[topic.name.lower()] = topic
    source_lookup: dict = {}
    for src in db.scalars(select(Source).where(readable_condition(Source, db, user))).all():
        source_lookup[src.id.lower()] = src.id
        source_lookup[src.name.lower()] = src.id
    event_sources: dict = {}
    for event_id, source_id in db.execute(
        select(EventEvidence.event_id, Post.source_id)
        .join(Evidence, Evidence.id == EventEvidence.evidence_id)
        .join(Post, Post.id == Evidence.post_id)
    ).all():
        event_sources.setdefault(event_id, set()).add(source_id)

    # Visible events
    event_rows = db.scalars(
        select(Event).where(readable_condition(Event, db, user))
    ).all()
    event_results = []
    for event in event_rows:
        if event.status == "withdrawn" or event.merged_into_id:
            continue
        if after or before:
            ts = event.first_published_at or event.occurred_at
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if after and ts < after:
                continue
            if before and ts >= before:
                continue
        if lang_values and not any(v in ("zh", "zh-cn", "zh-hans") for v in lang_values):
            continue
        text = f"{event.title} {event.headline} {event.summary}"
        if entity_values:
            matched_entity_ids = {entity_lookup.get(v.lower()) for v in entity_values if entity_lookup.get(v.lower())}
            if not (
                (event.subject_entity_id and event.subject_entity_id in matched_entity_ids)
                or any(v.lower() in text.lower() for v in entity_values)
            ):
                continue
        if topic_values:
            from ..domain import topics_for_event

            wanted_topic_ids = {t.id for t in (topic_lookup.get(v.lower()) for v in topic_values) if t is not None}
            event_topic_ids = {t.id for t in topics_for_event(db, user, event)}
            if not (wanted_topic_ids & event_topic_ids):
                continue
        if source_values:
            wanted_source_ids = {source_lookup.get(v.lower(), v) for v in source_values}
            if not (wanted_source_ids & event_sources.get(event.id, set())):
                continue
        if not _match_text(text, parsed):
            continue
        score = 0
        for term in parsed["terms"] + parsed["phrases"]:
            score += text.lower().count(term)
        if sort == "importance":
            score = event.score
        elif sort == "latest":
            score = 0
        snippet = _snippet(text, parsed["terms"] + parsed["phrases"])
        event_results.append({
            "id": event.id,
            "type": "event",
            "title": event.headline,
            "summary": snippet or event.summary,
            "score": event.score,
            "verification": event.verification,
            "action": event.action,
            "subject": event.subject,
            "firstPublishedAt": event.first_published_at.isoformat() if event.first_published_at else None,
            "relevance": round(score, 2),
        })
    if sort == "latest":
        event_results.sort(key=lambda r: r["firstPublishedAt"] or "", reverse=True)
    elif sort == "importance":
        event_results.sort(key=lambda r: r["score"], reverse=True)
    else:
        event_results.sort(key=lambda r: (-r["relevance"], -(r["firstPublishedAt"] or "").__hash__()))

    # Visible posts: filtering, count, relevance ordering and pagination run in the database.
    # Materializing the whole corpus here made a 500k-post search take ~60 seconds.
    post_conditions: list = [readable_condition(Post, db, user), Post.status == "active"]
    published_expr = func.coalesce(Post.published_at, Post.observed_at)
    if after:
        post_conditions.append(published_expr >= after)
    if before:
        post_conditions.append(published_expr < before)
    if lang_values:
        allowed_langs = set(lang_values)
        for lang in lang_values:
            for idx in range(1, len(lang) + 1):
                allowed_langs.add(lang[:idx])
        allowed_langs.add("")
        post_conditions.append(func.lower(Post.language).in_(allowed_langs))
    excerpt_expr = case(
        (Post.content_level == "link_only", literal("")),
        (func.coalesce(Post.content, "") != "", func.coalesce(Post.content, "")),
        else_=func.coalesce(Post.summary, ""),
    )
    searchable = func.lower(
        func.coalesce(Post.title, "") + " " + excerpt_expr
    )
    if source_values:
        wanted_source_ids = {source_lookup.get(v.lower(), v) for v in source_values}
        source_matches = [Post.source_id.in_(wanted_source_ids)]
        source_text = func.lower(
            func.coalesce(Post.source_id, "") + " " + func.coalesce(Post.title, "") + " " + excerpt_expr
        )
        for value in source_values:
            source_matches.append(source_text.like(_like_contains(value), escape="\\"))
        post_conditions.append(or_(*source_matches))
    post_terms = parsed["terms"] + parsed["phrases"]
    for term in post_terms:
        post_conditions.append(searchable.like(_like_contains(term), escape="\\"))
    for excluded in parsed["exclude"]:
        post_conditions.append(~searchable.like(_like_contains(excluded), escape="\\"))

    relevance_expr = None
    for term in post_terms:
        term_text = str(term).lower()
        if not term_text:
            continue
        occurrences = (
            func.length(searchable) - func.length(func.replace(searchable, term_text, ""))
        ) / max(len(term_text), 1)
        relevance_expr = occurrences if relevance_expr is None else relevance_expr + occurrences
    if relevance_expr is None:
        relevance_expr = literal(0)
    post_total = int(db.scalar(select(func.count()).select_from(Post).where(*post_conditions)) or 0)
    post_rows = db.scalars(
        select(Post)
        .where(*post_conditions)
        .order_by(relevance_expr.desc(), published_expr.desc(), Post.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    post_results = []
    for post in post_rows:
        excerpt = post.summary if post.content_level == "link_only" else (post.content or post.summary or "")
        if post.content_level == "link_only":
            excerpt = ""
        text = f"{post.title} {excerpt}"
        if not _match_text(text, parsed):
            continue
        snippet = _snippet(text, post_terms)
        post_results.append({
            "id": post.id,
            "type": "post",
            "title": post.title,
            "summary": snippet or (post.summary or ""),
            "canonicalUrl": post.canonical_url,
            "contentLevel": post.content_level,
            "language": post.language,
            "publishedAt": post.published_at.isoformat() if post.published_at else None,
            "relevance": sum(text.lower().count(t) for t in post_terms),
        })

    # Entities / reports / tasks as lightweight groups (visibility applies too)
    entities = []
    for entity in db.scalars(select(Entity).where(readable_condition(Entity, db, user))).all():
        aliases = list(db.scalars(select(EntityAlias.alias).where(EntityAlias.entity_id == entity.id)).all())
        if _match_text(" ".join([entity.canonical_name] + aliases), parsed):
            entities.append({"id": entity.id, "type": "entity", "title": entity.canonical_name, "entityType": entity.type})
    entities = entities[:20]
    reports = []
    for report in db.scalars(select(Report)).all():
        edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
        if edition is not None and edition.status in ("published", "corrected", "withdrawn", "superseded") and edition.audience_scope_id:
            allowed = can_read(
                db, user, scope_id=edition.audience_scope_id, classification=edition.audience_classification,
                owner_id=report.owner_id, object_type="report", object_id=report.id,
            )
        else:
            allowed = can_read(
                db, user, scope_id=report.scope_id, classification=report.classification,
                owner_id=report.owner_id, object_type="report", object_id=report.id,
            )
        if allowed and _match_text(report.title, parsed):
            reports.append({"id": report.id, "type": "report", "title": report.title, "status": report.status})
    reports = reports[:20]
    tasks = [
        {"id": t.id, "type": "task", "title": t.title, "status": t.status}
        for t in db.scalars(select(Task).where(readable_condition(Task, db, user))).all()
        if _match_text(t.title + " " + (t.description or ""), parsed)
    ][:20]
    return {
        "query": raw_query,
        "explained": describe_query(parsed),
        "groups": {
            "events": {"total": len(event_results), "items": event_results[offset: offset + limit]},
            "posts": {"total": post_total, "items": post_results},
            "entities": {"total": len(entities), "items": entities},
            "reports": {"total": len(reports), "items": reports},
            "tasks": {"total": len(tasks), "items": tasks},
        },
        "parsed": parsed,
    }


def _snippet(text: str, terms: list[str]) -> str:
    if not text:
        return ""
    lowered = text.lower()
    index = -1
    for term in terms:
        index = lowered.find(term)
        if index >= 0:
            break
    start = max(0, index - 40) if index >= 0 else 0
    return text[start:start + 180]
