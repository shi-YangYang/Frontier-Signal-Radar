from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..config import get_settings
from ..models import AnalysisRun, Answer, Citation, Event, EventEvidence, Evidence, Post, PostRevision, Scope, Thread, User
from ..policy import can_read, readable_condition
from .search import _snippet, tokenize

INSUFFICIENT_TEXT = "当前可见资料不足，建议扩大日期或调整关键词。"
NUM_RE = re.compile(r"\d+(?:\.\d+)?")


class AnalysisValidationError(ValueError):
    pass


def _validate_common(payload: dict, evidence_map: dict[str, Evidence]) -> None:
    required = ["eventRevision", "language", "headline", "facts", "impacts", "unresolved"]
    if not isinstance(payload, dict) or any(key not in payload for key in required):
        raise AnalysisValidationError("缺少必需字段。")
    if set(payload.keys()) - set(required):
        raise AnalysisValidationError("包含未定义字段。")
    if payload["language"] != "zh-CN":
        raise AnalysisValidationError("language 必须为 zh-CN。")
    if not isinstance(payload["headline"], str) or not (1 <= len(payload["headline"]) <= 90):
        raise AnalysisValidationError("headline 长度必须为 1-90。")
    if not isinstance(payload["facts"], list) or not isinstance(payload["impacts"], list) or not isinstance(payload["unresolved"], list):
        raise AnalysisValidationError("facts / impacts / unresolved 必须为数组。")
    if not payload["facts"] and not payload["unresolved"]:
        raise AnalysisValidationError("事实为空时必须给出 unresolved。")
    for fact in payload["facts"]:
        if not isinstance(fact, dict) or set(fact.keys()) != {"statement", "evidenceIds"}:
            raise AnalysisValidationError("fact 字段不合法。")
        statement = fact.get("statement")
        ids = fact.get("evidenceIds")
        if not isinstance(statement, str) or not statement.strip():
            raise AnalysisValidationError("statement 不能为空。")
        if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids):
            raise AnalysisValidationError("evidenceIds 必须是非空唯一数组。")
        combined_text = ""
        for eid in ids:
            ev = evidence_map.get(eid)
            if ev is None or ev.status != "active":
                raise AnalysisValidationError(f"未知或不可用证据：{eid}")
            combined_text += " " + (ev.quote or "")
        # Numeric consistency check: numbers asserted in the fact must appear in cited excerpts.
        for number in NUM_RE.findall(statement):
            if number not in combined_text:
                raise AnalysisValidationError(f"数字 {number} 未被引用片段支持。")
    for impact in payload["impacts"]:
        required_impact = {"profileRevision", "hypothesis", "condition", "check", "evidenceIds"}
        if not isinstance(impact, dict) or set(impact.keys()) != required_impact:
            raise AnalysisValidationError("impact 字段不合法。")
        if any(not isinstance(impact[k], str) or not impact[k].strip() for k in ("profileRevision", "hypothesis", "condition", "check")):
            raise AnalysisValidationError("impact 文本字段不能为空。")
        ids = impact.get("evidenceIds")
        if not isinstance(ids, list) or not ids or any(eid not in evidence_map or evidence_map[eid].status != "active" for eid in ids):
            raise AnalysisValidationError("impact 引用证据无效。")


def validate_analysis(payload: dict, evidence_map: dict[str, Evidence]) -> dict:
    _validate_common(payload, evidence_map)
    # link_only sources cannot feed summaries/facts.
    for eid in {eid for fact in payload["facts"] for eid in fact["evidenceIds"]} | {eid for imp in payload["impacts"] for eid in imp["evidenceIds"]}:
        if evidence_map[eid].rights == "link_only":
            raise AnalysisValidationError("link_only 来源不得进入摘要或事实。")
    return payload


def offline_analyze_event(event: Event, evidences: list[Evidence]) -> dict:
    usable = [e for e in evidences if e.status == "active" and e.rights != "link_only"]
    facts = []
    for ev in usable[:3]:
        quote = (ev.quote or "").strip()
        if quote:
            facts.append({"statement": quote, "evidenceIds": [ev.id]})
    unresolved = [] if len({e.origin_family for e in usable}) >= 2 else ["独立来源不足，需人工核实适用范围与生效时间。"]
    headline = event.headline[:90] if event.headline else event.title[:90]
    return {
        "eventRevision": f"{event.id}-r{event.current_rev}",
        "language": "zh-CN",
        "headline": headline,
        "facts": facts,
        "impacts": [],
        "unresolved": unresolved or ([] if facts else ["资料不足，未能提取可支持事实。"]),
    }


def _visible_text_for_event(db: DBSession, user: User, event: Event) -> tuple[str, list[Evidence]]:
    evidences = db.scalars(
        select(Evidence)
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
    ).all()
    # Filter evidence readability by scope/classification (same as event; extra ACL may differ).
    from ..policy import can_read

    readable_ev: list[Evidence] = []
    texts = [event.title, event.headline, event.summary]
    for ev in evidences:
        if not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
            continue
        readable_ev.append(ev)
        if ev.rights == "link_only":
            continue
        if ev.quote:
            texts.append(ev.quote)
    # Include post excerpts only if licensed/excerpt, never link_only content.
    posts = db.scalars(
        select(Post)
        .join(Evidence, Evidence.post_id == Post.id)
        .join(EventEvidence, EventEvidence.evidence_id == Evidence.id)
        .where(EventEvidence.event_id == event.id)
        .distinct()
    ).all()
    seen_posts = set()
    for post in posts:
        if post.id in seen_posts or post.content_level == "link_only":
            continue
        seen_posts.add(post.id)
        texts.append(post.summary or post.content[:1000])
    return " ".join(t for t in texts if t), readable_ev


def _relevance(text: str, question: str) -> float:
    q_tokens = tokenize(question)
    lowered = text.lower()
    hits = sum(1 for t in q_tokens if len(t) > 1 and t in lowered)
    return hits / max(1, len(q_tokens))


def answer_question(
    db: DBSession,
    user: User,
    *,
    question: str,
    thread_id: Optional[str] = None,
    filters: Optional[dict] = None,
    evidence_ids: Optional[list] = None,
    model: str = "offline-rules",
) -> Answer:
    """Retrieval-augmented answer with mandatory citations and explicit refusal path.

    The offline implementation is deterministic and never calls an external network. If a
    provider is configured in the future, retrieval and citation re-validation remain here.
    """
    if not question or not question.strip():
        raise ValueError("问题不能为空。")
    filters = filters or {}
    evidence_ids = evidence_ids or []
    settings = get_settings()
    thread = db.get(Thread, thread_id) if thread_id else None
    if thread_id and (thread is None or thread.user_id != user.id or thread.deleted_at is not None):
        raise PermissionError("无权访问该会话")
    if thread is not None and not filters and isinstance(thread.scope_filter, dict) and thread.scope_filter:
        # Follow-up questions inherit the original scoped retrieval unless the caller overrides it.
        filters = dict(thread.scope_filter)
    if thread is None:
        thread = Thread(user_id=user.id, title=question.strip()[:80], scope_filter=filters)
        db.add(thread)
        db.flush()

    # 1) authorize and retrieve candidate events/posts before ranking.
    event_rows = db.scalars(select(Event).where(readable_condition(Event, db, user))).all()
    topic_filter = filters.get("topicId")
    scope_filter = filters.get("scopeId")
    after = filters.get("after")
    before = filters.get("before")
    candidates = []
    for event in event_rows:
        if event.status == "withdrawn" or event.merged_into_id:
            continue
        if scope_filter and event.scope_id != scope_filter:
            continue
        if topic_filter:
            from ..domain import auto_topic_match
            from ..models import Topic, TopicEvent

            topic = db.get(Topic, str(topic_filter))
            if topic is None or not can_read(
                db, user, scope_id=topic.scope_id, classification=topic.classification,
                object_type="topic", object_id=topic.id,
            ):
                continue
            link = db.scalar(select(TopicEvent).where(TopicEvent.topic_id == topic.id, TopicEvent.event_id == event.id))
            if link is not None:
                if link.excluded:
                    continue
            elif not auto_topic_match(topic, event):
                continue
        if after or before:
            ts = event.first_published_at
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if after and ts < datetime.fromisoformat(after):
                continue
            if before and ts >= datetime.fromisoformat(before):
                continue
        text, evs = _visible_text_for_event(db, user, event)
        if evidence_ids:
            allowed = {e.id for e in evs} & set(evidence_ids)
            if not allowed:
                continue
        rel = _relevance(text, question)
        if rel <= 0:
            if topic_filter or evidence_ids:
                # Explicit topic/material restrictions authorize using those visible materials
                # even when the wording does not overlap lexically.
                rel = 0.01
            elif any(marker in question for marker in ("今天", "近期", "最新", "总结", "概览", "动态", "有什么", "变化")):
                # Broad overview questions may use the latest visible events.
                rel = 0.01
            else:
                # A specific query that matches no visible material must go to the explicit
                # refusal path rather than citing unrelated events.
                continue
        candidates.append((rel, event, text, evs))
    candidates.sort(key=lambda item: (-item[0], -(item[1].score or 0)))

    chosen = candidates[:8]
    basis = []
    citations = []
    for _, event, text, evs in chosen:
        usable = [e for e in evs if e.status == "active" and e.rights != "link_only"]
        for ev in usable[:2]:
            quote = (ev.quote or "")[:240]
            if not quote:
                continue
            citations.append({
                "evidenceId": ev.id,
                "eventId": event.id,
                "eventRevision": event.current_rev,
                "locator": ev.locator,
                "quote": quote,
                "originFamily": ev.origin_family,
            })
        if usable:
            basis.append({
                "eventId": event.id,
                "eventRevision": event.current_rev,
                "headline": event.headline,
                "summary": _snippet(text, [question[:12]]) or event.summary[:180],
                "verification": event.verification,
            })
    if not basis or not citations:
        short_answer = INSUFFICIENT_TEXT
        gaps = ["证据不足：未检索到当前身份有权查看且含许可引用的资料。"]
        status = "insufficient_evidence"
    else:
        lead = basis[0]
        short_answer = (
            f"根据当前可见的 {len(basis)} 条事件与 {len(citations)} 条证据："
            f"{lead['headline']}。{lead['summary'][:220]}"
        )
        gaps = []
        # surface gaps from events/revisions
        for _, event, _, _ in chosen[:3]:
            if event.verification == "disputed":
                gaps.append(f"事件「{event.headline}」存在证据分歧，请核对原始出处。")
            if event.verification == "pending":
                gaps.append(f"事件「{event.headline}」仍待核实。")
        if not gaps:
            gaps.append("以上结论仅基于当前可见资料与截至时间，未使用未授权外部来源。")
        status = "answered"
    now = datetime.now(timezone.utc)
    answer_scope_id = chosen[0][1].scope_id if chosen else None
    if not answer_scope_id:
        fallback_scope = db.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))
        answer_scope_id = fallback_scope.id if fallback_scope else None
    answer = Answer(
        thread_id=thread.id,
        user_id=user.id,
        question=question.strip(),
        filters=filters,
        short_answer=short_answer,
        basis=basis,
        gaps=gaps,
        as_of=now,
        citations=citations,
        status=status,
        model=model if settings.model_enabled else "offline-rules",
        scope_id=answer_scope_id,
        classification="restricted" if any(c[1].classification == "restricted" for c in chosen) else "internal",
    )
    db.add(answer)
    db.flush()
    for c in citations:
        cited_evidence = db.get(Evidence, c["evidenceId"])
        cited_rev = db.get(PostRevision, cited_evidence.post_revision_id) if cited_evidence is not None else None
        db.add(Citation(
            answer_id=answer.id, evidence_id=c["evidenceId"], evidence_version=cited_rev.rev if cited_rev else 1,
            locator=c["locator"], quote=c["quote"], supported=True,
        ))
    run = AnalysisRun(
        task="answer",
        scope_id=answer.scope_id or answer_scope_id or "",
        classification=answer.classification,
        input_refs=[{"eventId": c["eventId"], "rev": c["eventRevision"]} for c in citations],
        model=answer.model,
        prompt_rev="answer-v1",
        status="succeeded",
        validation={"citationCount": len(citations), "supported": True, "policy": "readable"},
        output={"status": status, "shortAnswer": short_answer[:300]},
        cache_key=f"answer:{user.id}:{hash(question) % 1000000}",
        tokens_in=len(question),
        tokens_out=len(short_answer),
        cost_usd=0.0,
        created_by=user.id,
    )
    db.add(run)
    return answer


def budget_status(db: DBSession) -> dict:
    settings = get_settings()
    from sqlalchemy import func
    from ..models import AppSetting
    from ..db import utcnow

    now = utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = db.scalar(
        select(func.coalesce(func.sum(AnalysisRun.cost_usd), 0.0)).where(AnalysisRun.created_at >= day_start)
    ) or 0.0
    limit = float(settings.model_daily_budget_usd)
    setting = db.scalar(select(AppSetting).where(AppSetting.key == "model_budget"))
    if setting is not None and isinstance(setting.value, dict):
        override = setting.value.get("dailyBudgetUsd")
        if isinstance(override, (int, float)) and override > 0:
            limit = float(override)
    ratio = (float(total) / limit) if limit > 0 else 1.0
    return {
        "usedUsd": round(float(total), 4),
        "budgetUsd": limit,
        "ratio": round(ratio, 4),
        "warning": ratio >= 0.8,
        "paused": ratio >= 1.0,
        "nonEssentialAnalysisAllowed": ratio < 1.0,
    }
