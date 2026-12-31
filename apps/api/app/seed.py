from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any, Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from .audit import audit
from .config import get_settings
from .db import new_id, utcnow
from .models import (
    AppSetting,
    AuditLog,
    Channel,
    Collection,
    CollectionItem,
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
    ObjectACL,
    Post,
    PostRevision,
    Preference,
    Profile,
    ProfileRevision,
    Report,
    ReportEdition,
    ReportSchedule,
    ReportTemplate,
    Rule,
    RuleRevision,
    SavedView,
    Scope,
    SearchChunk,
    Source,
    SourcePack,
    PackSource,
    Task,
    TaskHistory,
    Topic,
    TopicEvent,
    User,
    Watch,
    Reading,
)
from .security import hash_password, verify_password
from .services import scoring
from .services.search import tokenize

DEMO_PASSWORD = "demo1234!"
DEMO_PASSWORD_HASH_CACHE: dict = {}
logger = logging.getLogger("fsr.seed")


def _password_hash(password: str) -> str:
    # One hash per seed run is enough for the deterministic demo fixture.
    if password not in DEMO_PASSWORD_HASH_CACHE:
        DEMO_PASSWORD_HASH_CACHE[password] = hash_password(password)
    return DEMO_PASSWORD_HASH_CACHE[password]


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _get(db: DBSession, model, obj_id: str):
    return db.get(model, obj_id)


def ensure_default_company(db: DBSession) -> Scope:
    scope = db.get(Scope, "company")
    if scope is not None:
        return scope
    scope = db.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))
    if scope is not None:
        return scope
    scope = Scope(
        id="company",
        name="前沿信号实验室",
        kind="company",
        description="组织默认范围",
    )
    db.add(scope)
    db.flush()
    return scope


def ensure_default_admin(
    db: DBSession,
    password: Optional[str] = None,
    email: Optional[str] = None,
) -> Optional[User]:
    settings = get_settings()
    email = (email or settings.admin_email or "admin@frontier.local").strip().lower()
    candidate = password if isinstance(password, str) and password.strip() else settings.admin_password
    raw_password = candidate if isinstance(candidate, str) and candidate.strip() else None
    if raw_password is None:
        logger.warning("Skipped default admin bootstrap: explicit FSR_ADMIN_PASSWORD is required.")
        return None
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        changed = False
        if not verify_password(raw_password, existing.password_hash):
            existing.password_hash = _password_hash(raw_password)
            changed = True
        existing_roles = list(existing.roles or [])
        if "admin" not in existing_roles:
            existing_roles.append("admin")
            existing.roles = existing_roles
            changed = True
        if existing.status != "active":
            existing.status = "active"
            changed = True
        if changed:
            existing.policy_version = int(existing.policy_version or 1) + 1
        return existing
    company = ensure_default_company(db)
    user = User(
        id="usr_admin" if email == "admin@frontier.local" else new_id("usr"),
        email=email,
        display_name="系统管理员",
        password_hash=_password_hash(raw_password),
        status="active",
        roles=["admin"],
    )
    db.add(user)
    db.flush()
    db.add(Membership(user_id=user.id, scope_id=company.id, role="employee", is_responsible=True))
    return user


def _ensure_user(db: DBSession, user_id: str, email: str, display_name: str, global_roles: list) -> User:
    existing = db.get(User, user_id)
    if existing is not None:
        return existing
    user = User(
        id=user_id,
        email=email,
        display_name=display_name,
        password_hash=_password_hash(DEMO_PASSWORD),
        status="active",
        roles=global_roles,
        policy_version=1,
    )
    db.add(user)
    db.flush()
    return user


def _ensure_membership(db: DBSession, user_id: str, scope_id: str, role: str, *, responsible: bool = False) -> None:
    existing = db.scalar(
        select(Membership).where(
            Membership.user_id == user_id,
            Membership.scope_id == scope_id,
            Membership.role == role,
        )
    )
    if existing is None:
        db.add(Membership(user_id=user_id, scope_id=scope_id, role=role, is_responsible=responsible))


def _ensure_preference(db: DBSession, user_id: str, *, onboarding_done: bool = True) -> None:
    existing = db.scalar(select(Preference).where(Preference.user_id == user_id))
    if existing is None:
        db.add(
            Preference(
                id=f"pref-{user_id}",
                user_id=user_id,
                timezone="Asia/Shanghai",
                language="zh-CN",
                theme="system",
                density="comfortable",
                quiet_start="22:00",
                quiet_end="08:00",
                digest_mode="balanced",
                reduced_topics=[],
                onboarding_done=onboarding_done,
            )
        )


def _add_post_with_revision(
    db: DBSession,
    *,
    post_id: str,
    revision_id: str,
    source: Source,
    external_id: str,
    title: str,
    content: str,
    content_level: str,
    summary: str,
    published_at,
    observed_at,
    origin_family: str,
    language: str = "zh",
    canonical_url: Optional[str] = None,
    historical: bool = False,
) -> Post:
    existing = db.get(Post, post_id)
    if existing is not None:
        return existing
    url = canonical_url or f"https://demo.frontier.local/posts/{post_id}"
    fp = _fingerprint(f"{title}\n{content}")
    dedupe_key = _fingerprint(f"{source.id}:{external_id}")
    post = Post(
        id=post_id,
        source_id=source.id,
        scope_id=source.scope_id,
        classification=source.classification,
        external_id=external_id,
        canonical_url=url,
        dedupe_key=dedupe_key,
        language=language,
        title=title,
        content=content if content_level != "link_only" else "",
        content_level=content_level,
        summary=summary if content_level != "link_only" else None,
        fingerprint=fp,
        published_at=published_at,
        published_estimated=False,
        observed_at=observed_at,
        is_historical=historical,
        origin_family=origin_family,
        current_rev=1,
        status="active",
        raw={
            "provider": source.provider, "demo": True,
            "channel": (source.config or {}).get("channel"),
            "subcategory": (source.config or {}).get("subcategory"),
            "qualityTier": (source.config or {}).get("qualityTier"),
        },
    )
    db.add(post)
    db.flush()
    rev = PostRevision(
        id=revision_id,
        post_id=post.id,
        rev=1,
        title=title,
        content=post.content,
        summary=post.summary,
        fingerprint=fp,
        published_at=published_at,
    )
    db.add(rev)
    db.flush()
    if db.scalar(select(SearchChunk).where(SearchChunk.object_type == "post", SearchChunk.object_id == post.id, SearchChunk.revision == 1)) is None:
        text = title if content_level == "link_only" else f"{title} {summary}"
        db.add(
            SearchChunk(
                id=f"chk-post-{post_id}",
                object_type="post",
                object_id=post.id,
                revision=1,
                scope_id=post.scope_id,
                classification=post.classification,
                content_level=content_level,
                text=text,
                tokens=" ".join(tokenize(text)),
            )
        )
    return post


def _add_evidence(
    db: DBSession,
    *,
    evidence_id: str,
    post: Post,
    revision_id: str,
    rights: str,
    quote: Optional[str],
    origin_family: str,
) -> Evidence:
    existing = db.get(Evidence, evidence_id)
    if existing is not None:
        return existing
    evidence = Evidence(
        id=evidence_id,
        post_revision_id=revision_id,
        post_id=post.id,
        origin_family=origin_family,
        locator="content",
        quote=None if rights == "link_only" else quote,
        rights=rights,
        status="active",
        scope_id=post.scope_id,
        classification=post.classification,
        digest=post.fingerprint,
    )
    db.add(evidence)
    db.flush()
    return evidence


def _event_chunk(db: DBSession, event: Event) -> None:
    exists = db.scalar(
        select(SearchChunk).where(
            SearchChunk.object_type == "event",
            SearchChunk.object_id == event.id,
            SearchChunk.revision == event.current_rev,
        )
    )
    if exists is not None:
        return
    text = f"{event.title} {event.headline} {event.summary}"
    db.add(
        SearchChunk(
            id=f"chk-event-{event.id}-r{event.current_rev}",
            object_type="event",
            object_id=event.id,
            revision=event.current_rev,
            scope_id=event.scope_id,
            classification=event.classification,
            content_level="excerpt",
            text=text,
            tokens=" ".join(tokenize(text)),
        )
    )
    db.flush()


def _add_event(
    db: DBSession,
    *,
    event_id: str,
    revision_id: str,
    scope_id: str,
    classification: str,
    subject: str,
    subject_entity_id: Optional[str],
    action: str,
    obj: Optional[str],
    title: str,
    headline: str,
    summary: str,
    verification: str,
    first_published_at,
    occurred_at,
    effective_at,
    change_type: str,
    facts: list,
    unresolved: list,
    evidence_rows: list,
    score_e: float,
    novelty: float = 1.0,
    hours_since_change: float = 2.0,
    owner_id: Optional[str] = None,
) -> Event:
    existing = db.get(Event, event_id)
    if existing is not None:
        return existing
    score, components = scoring.score_importance(
        evidence_quality=score_e,
        change_type=change_type,
        novelty=novelty,
        hours_since_change=hours_since_change,
        conflict=False,
    )
    event = Event(
        id=event_id,
        scope_id=scope_id,
        classification=classification,
        owner_id=owner_id,
        subject=subject,
        action=action,
        object=obj,
        subject_entity_id=subject_entity_id,
        title=title,
        headline=headline,
        summary=summary,
        verification=verification,
        status="active",
        score=score,
        score_components=components,
        scoring_version=scoring.SCORING_VERSION,
        occurred_at=occurred_at,
        effective_at=effective_at,
        first_published_at=first_published_at,
        occurred_estimated=False,
        current_rev=1,
        change_type=change_type,
        source_kind="collected",
    )
    db.add(event)
    db.flush()
    revision = EventRevision(
        id=revision_id,
        event_id=event.id,
        rev=1,
        headline=headline,
        summary=summary,
        facts=facts,
        unresolved=unresolved,
        status="active",
        score=score,
        score_components=components,
        verification=verification,
        change_reason="初始采集与归并（演示）",
        created_by=owner_id,
    )
    db.add(revision)
    db.flush()
    for evidence, stance, assertion in evidence_rows:
        exists = db.scalar(
            select(EventEvidence).where(
                EventEvidence.event_id == event.id,
                EventEvidence.evidence_id == evidence.id,
            )
        )
        if exists is None:
            db.add(
                EventEvidence(
                    event_id=event.id,
                    event_revision_id=revision.id,
                    evidence_id=evidence.id,
                    assertion=assertion,
                    stance=stance,
                    locator="content",
                )
            )
    _event_chunk(db, event)
    return event


def seed_demo(db: DBSession) -> dict:
    """Create the explicit fictional demo scenario. Safe to call repeatedly."""
    now = utcnow()
    company = ensure_default_company(db)
    settings = get_settings()
    if not settings.demo_data:
        # Direct explicit calls from tests/CLI are allowed; production startup guards the call.
        pass

    scopes = {
        "company": company,
        "team-product": Scope(id="team-product", name="产品与商业团队", kind="team", parent_id="company", description="产品、竞品与推理成本研究团队"),
        "team-engineering": Scope(id="team-engineering", name="工程与芯片团队", kind="team", parent_id="company", description="工程与芯片研究团队"),
        "project-eng-secret": Scope(id="project-eng-secret", name="芯片流片专项（受限）", kind="project", parent_id="team-engineering", description="仅项目成员可读的受限项目"),
    }
    for scope_id, scope in scopes.items():
        if db.get(Scope, scope_id) is None:
            db.add(scope)
    db.flush()

    users = {
        "admin": _ensure_user(db, "usr_admin", "admin@frontier.local", "运维管理员", ["admin"]),
        "auditor": _ensure_user(db, "usr_auditor", "auditor@frontier.local", "审计员", ["auditor"]),
        "employee": _ensure_user(db, "usr_employee", "employee@frontier.local", "产品专员", []),
        "analyst": _ensure_user(db, "usr_analyst", "analyst@frontier.local", "产品分析员", []),
        "reviewer": _ensure_user(db, "usr_reviewer", "reviewer@frontier.local", "产品审核人", []),
        "lead": _ensure_user(db, "usr_lead", "lead@frontier.local", "产品负责人", []),
        "eng": _ensure_user(db, "usr_eng", "eng@frontier.local", "工程研究员", []),
    }
    memberships = [
        ("usr_admin", "company", "employee", True),
        ("usr_auditor", "company", "employee", False),
        ("usr_employee", "team-product", "employee", False),
        ("usr_analyst", "team-product", "analyst", False),
        ("usr_reviewer", "team-product", "reviewer", False),
        ("usr_reviewer", "company", "reviewer", False),
        ("usr_lead", "team-product", "team_lead", True),
        ("usr_lead", "company", "team_lead", False),
        ("usr_eng", "team-engineering", "employee", True),
        ("usr_eng", "project-eng-secret", "employee", False),
    ]
    for uid, sid, role, responsible in memberships:
        _ensure_membership(db, uid, sid, role, responsible=responsible)
    _ensure_preference(db, "usr_admin", onboarding_done=True)
    _ensure_preference(db, "usr_auditor", onboarding_done=True)
    _ensure_preference(db, "usr_employee", onboarding_done=False)
    _ensure_preference(db, "usr_analyst", onboarding_done=True)
    _ensure_preference(db, "usr_reviewer", onboarding_done=True)
    _ensure_preference(db, "usr_lead", onboarding_done=True)
    _ensure_preference(db, "usr_eng", onboarding_done=True)

    # Sources and packs
    sources = {}
    for sid, name, provider, url, rights, schedule, owner, scope_id, last_ok, cursor in [
        (
            "src-demo-rss", "白桦云官方博客（演示）", "rss",
            "https://blog.baihuayun.example/feed.xml", "excerpt", 3600, "usr_analyst", "company",
            now - timedelta(hours=1),
            {"lastRunAt": (now - timedelta(hours=1)).isoformat(), "lastItemId": "bh-price-2026", "lastPublishedAt": (now - timedelta(hours=1)).isoformat()},
        ),
        (
            "src-demo-manual", "人工提交与演示授权原文", "manual",
            "https://news.baihuayun.example/price", "licensed_full", 0, "usr_analyst", "company",
            now - timedelta(hours=2),
            {"lastRunAt": (now - timedelta(hours=2)).isoformat(), "lastItemId": "manual-price-2026"},
        ),
        (
            "src-demo-eng", "工程团队内部纪要（受限）", "manual",
            "https://internal.eng.example/chip-tapeout", "excerpt", 0, "usr_eng", "project-eng-secret",
            now - timedelta(hours=6),
            {"lastRunAt": (now - timedelta(hours=6)).isoformat(), "lastItemId": "eng-tapeout-1"},
        ),
    ]:
        existing = db.get(Source, sid)
        if existing is None:
            existing = Source(
                id=sid,
                name=name,
                provider=provider,
                url=url,
                normalized_key=url.rstrip("/").lower(),
                scope_id=scope_id,
                owner_id=owner,
                rights=rights,
                schedule_seconds=schedule,
                state="active",
                config={
                    "demo": True,
                    "channel": "hardtech" if sid == "src-demo-eng" else "ai_dev",
                    "subcategory": "engineering" if sid == "src-demo-eng" else "lab",
                    "qualityTier": "primary",
                },
                cursor=cursor,
                last_run_at=last_ok,
                last_ok_at=last_ok,
                last_error=None,
                consecutive_failures=0,
                health_threshold=3,
                classification="restricted" if scope_id == "project-eng-secret" else "internal",
            )
            db.add(existing)
        sources[sid] = existing
    db.flush()

    pack = db.get(SourcePack, "pack-demo-core")
    if pack is None:
        pack = SourcePack(
            id="pack-demo-core",
            name="推理与产品核心来源",
            scope_id="team-product",
            description="演示来源分组：官方博客与人工提交原文",
            enabled=True,
        )
        db.add(pack)
        db.flush()
        for sid in ("src-demo-rss", "src-demo-manual"):
            if db.scalar(select(PackSource).where(PackSource.pack_id == pack.id, PackSource.source_id == sid)) is None:
                db.add(PackSource(pack_id=pack.id, source_id=sid))

    # Posts / revisions / evidence (3 same-origin reports for event 1)
    rss = sources["src-demo-rss"]
    manual = sources["src-demo-manual"]
    eng_source = sources["src-demo-eng"]
    post1 = _add_post_with_revision(
        db, post_id="post-1", revision_id="prev-1", source=manual,
        external_id="manual-price-2026", title="云舟推理 API 价格调整公告（演示原文）",
        content="白桦云公告：自 2026 年 1 月 1 日起，云舟推理 API 在中国大陆区域按量计费单价下调 20%。本资料为虚构演示内容。",
        content_level="licensed_full", summary="云舟推理 API 在中国大陆区域按量计费单价下调 20%，自次日起生效。",
        published_at=now - timedelta(hours=2), observed_at=now - timedelta(hours=1, minutes=45),
        origin_family="baihuayun", canonical_url="https://news.baihuayun.example/price",
    )
    post2 = _add_post_with_revision(
        db, post_id="post-2", revision_id="prev-2", source=rss,
        external_id="media-price-1", title="白桦云云舟推理价格下调两成（转载）",
        content="据报道，白桦云宣布云舟推理 API 按量计费单价下调 20%，适用于中国大陆区域。",
        content_level="excerpt", summary="白桦云宣布云舟推理 API 单价下调 20%，适用于中国大陆区域。",
        published_at=now - timedelta(hours=1, minutes=50), observed_at=now - timedelta(hours=1, minutes=40),
        origin_family="baihuayun", canonical_url="https://media.example/deal/price",
    )
    post3 = _add_post_with_revision(
        db, post_id="post-3", revision_id="prev-3", source=rss,
        external_id="community-price-1", title="社区讨论：云舟推理价格调整",
        content="", content_level="link_only", summary="",
        published_at=now - timedelta(hours=1, minutes=30), observed_at=now - timedelta(hours=1, minutes=20),
        origin_family="baihuayun", canonical_url="https://forum.example/thread/price",
    )
    evd1 = _add_evidence(db, evidence_id="evd-1", post=post1, revision_id="prev-1", rights="licensed_full", quote="云舟推理 API 在中国大陆区域按量计费单价下调 20%，自次日起生效。", origin_family="baihuayun")
    evd2 = _add_evidence(db, evidence_id="evd-2", post=post2, revision_id="prev-2", rights="excerpt", quote="白桦云宣布云舟推理 API 单价下调 20%，适用于中国大陆区域。", origin_family="baihuayun")
    evd3 = _add_evidence(db, evidence_id="evd-3", post=post3, revision_id="prev-3", rights="link_only", quote=None, origin_family="baihuayun")

    post4 = _add_post_with_revision(
        db, post_id="post-4", revision_id="prev-4", source=rss,
        external_id="yunzhou-20-official", title="白桦云发布云舟 2.0 推理引擎",
        content="白桦云正式发布云舟 2.0 推理引擎，支持更长上下文和批处理调度。",
        content_level="excerpt", summary="云舟 2.0 推理引擎正式发布，增强批处理调度能力。",
        published_at=now - timedelta(days=3), observed_at=now - timedelta(days=3),
        origin_family="baihuayun-official", canonical_url="https://blog.baihuayun.example/yunzhou-2",
    )
    post5 = _add_post_with_revision(
        db, post_id="post-5", revision_id="prev-5", source=rss,
        external_id="yunzhou-20-media", title="云舟 2.0 发布：推理引擎升级",
        content="科技媒体称，白桦云发布云舟 2.0 推理引擎，重点提升批处理调度。",
        content_level="excerpt", summary="白桦云发布云舟 2.0，重点提升批处理调度。",
        published_at=now - timedelta(days=3) + timedelta(minutes=20), observed_at=now - timedelta(days=3) + timedelta(minutes=20),
        origin_family="techdaily", canonical_url="https://techdaily.example/yunzhou-2",
    )
    evd4 = _add_evidence(db, evidence_id="evd-4", post=post4, revision_id="prev-4", rights="excerpt", quote="白桦云正式发布云舟 2.0 推理引擎，支持更长上下文和批处理调度。", origin_family="baihuayun-official")
    evd5 = _add_evidence(db, evidence_id="evd-5", post=post5, revision_id="prev-5", rights="excerpt", quote="科技媒体称，白桦云发布云舟 2.0 推理引擎，重点提升批处理调度。", origin_family="techdaily")

    post6 = _add_post_with_revision(
        db, post_id="post-6", revision_id="prev-6", source=rss,
        external_id="jobs-1", title="白桦云招聘推理基础设施工程师",
        content="白桦云发布招聘信息，招聘推理基础设施工程师，负责云舟推理集群。",
        content_level="excerpt", summary="白桦云招聘推理基础设施工程师。",
        published_at=now - timedelta(days=5), observed_at=now - timedelta(days=5),
        origin_family="jobs-board", canonical_url="https://jobs.example/baihuayun/infra",
    )
    evd6 = _add_evidence(db, evidence_id="evd-6", post=post6, revision_id="prev-6", rights="excerpt", quote="白桦云发布招聘信息，招聘推理基础设施工程师，负责云舟推理集群。", origin_family="jobs-board")

    post7 = _add_post_with_revision(
        db, post_id="post-7", revision_id="prev-7", source=rss,
        external_id="research-batch-1", title="研究：批处理推理调度可降低单位算力等待时间",
        content="一篇演示研究论文提出批处理推理调度方法，在特定负载下降低单位算力等待时间。",
        content_level="excerpt", summary="演示研究：批处理推理调度在特定负载下降低单位算力等待时间。",
        published_at=now - timedelta(days=9), observed_at=now - timedelta(days=9),
        origin_family="arxiv-demo", canonical_url="https://papers.example/batch-inference",
    )
    post8 = _add_post_with_revision(
        db, post_id="post-8", revision_id="prev-8", source=rss,
        external_id="research-batch-2", title="实验室复现批处理推理调度实验",
        content="演示实验室报告称复现了批处理推理调度实验，结果仅适用于特定条件。",
        content_level="excerpt", summary="演示实验室复现批处理推理调度实验，结果仅适用于特定条件。",
        published_at=now - timedelta(days=9) + timedelta(hours=3), observed_at=now - timedelta(days=9) + timedelta(hours=3),
        origin_family="lab-demo", canonical_url="https://lab.example/batch-inference-repro",
    )
    evd7 = _add_evidence(db, evidence_id="evd-7", post=post7, revision_id="prev-7", rights="excerpt", quote="演示研究论文提出批处理推理调度方法，在特定负载下降低单位算力等待时间。", origin_family="arxiv-demo")
    evd8 = _add_evidence(db, evidence_id="evd-8", post=post8, revision_id="prev-8", rights="excerpt", quote="演示实验室报告称复现了批处理推理调度实验，结果仅适用于特定条件。", origin_family="lab-demo")

    post9 = _add_post_with_revision(
        db, post_id="post-9", revision_id="prev-9", source=eng_source,
        external_id="eng-tapeout-1", title="内部芯片流片进度纪要（受限）",
        content="第一批芯片流片已回片，内部测试数据仅限项目组查阅。请勿在项目范围外传播。",
        content_level="licensed_full", summary="第一批流片已回片，测试数据仅限项目组。",
        published_at=now - timedelta(days=1), observed_at=now - timedelta(days=1),
        origin_family="internal-eng", canonical_url="https://internal.eng.example/chip-tapeout",
    )
    evd9 = _add_evidence(db, evidence_id="evd-9", post=post9, revision_id="prev-9", rights="licensed_full", quote="第一批芯片流片已回片，内部测试数据仅限项目组查阅。", origin_family="internal-eng")

    # Entities
    entities = [
        Entity(id="ent-baihuayun", type="company", canonical_name="白桦云", domain="baihuayun.example", qualifiers={"region": "中国"}, scope_id="company", classification="internal", owner_id="usr_analyst", status="active"),
        Entity(id="ent-yunzhou", type="product", canonical_name="云舟", domain="baihuayun.example", qualifiers={"vendor": "白桦云", "category": "AI 推理服务"}, parent_id="ent-baihuayun", scope_id="company", classification="internal", owner_id="usr_analyst", status="active"),
        Entity(id="ent-yunzhou-20", type="product", canonical_name="云舟 2.0", domain="baihuayun.example", qualifiers={"vendor": "白桦云", "category": "推理引擎"}, parent_id="ent-yunzhou", scope_id="company", classification="internal", owner_id="usr_analyst", status="active"),
        Entity(id="ent-qinglan", type="company", canonical_name="青岚智算", domain="qinglan.example", qualifiers={"region": "中国", "note": "虚构竞品"}, scope_id="company", classification="internal", owner_id="usr_analyst", status="active"),
        Entity(id="ent-qinglan-x1", type="product", canonical_name="青岚 X1", domain="qinglan.example", qualifiers={"vendor": "青岚智算", "category": "AI 加速卡"}, parent_id="ent-qinglan", scope_id="company", classification="internal", owner_id="usr_analyst", status="active"),
    ]
    for entity in entities:
        if db.get(Entity, entity.id) is None:
            db.add(entity)
    db.flush()
    aliases = [
        ("ent-baihuayun", "白桦云科技", "zh"),
        ("ent-baihuayun", "BirchCloud", "en"),
        ("ent-yunzhou", "云舟推理", "zh"),
        ("ent-yunzhou", "Yunzhou", "en"),
        ("ent-qinglan", "Qinglan Compute", "en"),
        ("ent-qinglan-x1", "X1", "en"),
    ]
    for entity_id, alias, language in aliases:
        if db.scalar(select(EntityAlias).where(EntityAlias.entity_id == entity_id, EntityAlias.alias == alias)) is None:
            db.add(EntityAlias(entity_id=entity_id, alias=alias, language=language))
    relations = [
        ("ent-baihuayun", "ent-yunzhou", "owns"),
        ("ent-yunzhou", "ent-yunzhou-20", "product"),
        ("ent-baihuayun", "ent-qinglan", "competitor"),
        ("ent-qinglan", "ent-qinglan-x1", "owns"),
    ]
    for from_id, to_id, kind in relations:
        if db.scalar(select(EntityRelation).where(EntityRelation.from_entity_id == from_id, EntityRelation.to_entity_id == to_id, EntityRelation.kind == kind)) is None:
            db.add(EntityRelation(from_entity_id=from_id, to_entity_id=to_id, kind=kind, meta={}))

    # Events
    evt1 = _add_event(
        db, event_id="evt-1", revision_id="evr-1", scope_id="company", classification="internal",
        subject="白桦云", subject_entity_id="ent-baihuayun", action="price_change", obj="云舟推理 API",
        title="白桦云下调云舟推理 API 价格",
        headline="白桦云将云舟推理 API 单价下调 20%",
        summary="白桦云公告称，云舟推理 API 按量计费单价下调 20%，适用于中国大陆区域，新价格自公告次日起生效。",
        verification="verified", first_published_at=now - timedelta(hours=2), occurred_at=now - timedelta(hours=3),
        effective_at=now + timedelta(hours=22), change_type="price_change",
        facts=[
            {"id": "fact-1", "statement": "白桦云将云舟推理 API 按量计费单价下调 20%，适用于中国大陆区域。", "evidenceIds": ["evd-1", "evd-2"], "verification": "verified"},
            {"id": "fact-2", "statement": "新价格自公告次日起生效。", "evidenceIds": ["evd-1"], "verification": "verified"},
        ],
        unresolved=[],
        evidence_rows=[(evd1, "support", "公告原文：按量计费单价下调 20%"), (evd2, "support", "转载：适用于中国大陆区域"), (evd3, "support", "社区讨论链接")],
        score_e=0.6, hours_since_change=2.0, owner_id="usr_analyst",
    )
    evt2 = _add_event(
        db, event_id="evt-2", revision_id="evr-2", scope_id="company", classification="internal",
        subject="白桦云", subject_entity_id="ent-baihuayun", action="official_release", obj="云舟 2.0",
        title="白桦云发布云舟 2.0 推理引擎",
        headline="白桦云发布云舟 2.0 推理引擎",
        summary="白桦云正式发布云舟 2.0 推理引擎，增强批处理调度能力；媒体独立报道已交叉印证。",
        verification="verified", first_published_at=now - timedelta(days=3), occurred_at=now - timedelta(days=3),
        effective_at=now - timedelta(days=3), change_type="official_release",
        facts=[{"id": "fact-3", "statement": "白桦云正式发布云舟 2.0 推理引擎，支持更长上下文和批处理调度。", "evidenceIds": ["evd-4", "evd-5"], "verification": "verified"}],
        unresolved=[],
        evidence_rows=[(evd4, "support", "官方博客发布说明"), (evd5, "support", "科技媒体独立报道")],
        score_e=1.0, hours_since_change=72.0, owner_id="usr_analyst",
    )
    evt3 = _add_event(
        db, event_id="evt-3", revision_id="evr-3", scope_id="company", classification="internal",
        subject="白桦云", subject_entity_id="ent-baihuayun", action="hiring", obj="推理基础设施团队",
        title="白桦云招聘推理基础设施工程师",
        headline="白桦云招聘推理基础设施工程师，负责云舟推理集群",
        summary="公开招聘信息显示，白桦云招聘推理基础设施工程师，负责云舟推理集群。",
        verification="pending", first_published_at=now - timedelta(days=5), occurred_at=now - timedelta(days=5),
        effective_at=None, change_type="hiring",
        facts=[{"id": "fact-4", "statement": "白桦云招聘推理基础设施工程师，负责云舟推理集群。", "evidenceIds": ["evd-6"], "verification": "pending"}],
        unresolved=["招聘信息为公开招聘聚合信号，尚待确认岗位数量与团队归属。"],
        evidence_rows=[(evd6, "support", "公开招聘页面")],
        score_e=0.6, hours_since_change=120.0, owner_id="usr_analyst",
    )
    evt4 = _add_event(
        db, event_id="evt-4", revision_id="evr-4", scope_id="company", classification="internal",
        subject="批处理推理", subject_entity_id=None, action="major_research", obj="推理调度",
        title="研究：批处理推理调度可降低单位算力等待时间",
        headline="演示研究：批处理推理调度在特定负载下降低单位算力等待时间",
        summary="一篇演示研究论文提出批处理推理调度方法，实验室复现结果仅适用于特定负载条件。",
        verification="verified", first_published_at=now - timedelta(days=9), occurred_at=now - timedelta(days=9),
        effective_at=None, change_type="major_research",
        facts=[{"id": "fact-5", "statement": "演示研究论文提出批处理推理调度方法，在特定负载下降低单位算力等待时间。", "evidenceIds": ["evd-7", "evd-8"], "verification": "verified"}],
        unresolved=["实验条件与生产负载的差异尚待验证。"],
        evidence_rows=[(evd7, "support", "论文摘要"), (evd8, "support", "实验室复现报告")],
        score_e=1.0, hours_since_change=216.0, owner_id="usr_analyst",
    )
    evt5 = _add_event(
        db, event_id="evt-5", revision_id="evr-5", scope_id="project-eng-secret", classification="restricted",
        subject="工程团队", subject_entity_id=None, action="major_research", obj="内部芯片流片专项",
        title="内部芯片流片进度：首轮流片已回片",
        headline="内部芯片流片进度：首轮流片已回片",
        summary="芯片流片项目内部进度：第一批流片已回片，测试数据仅限项目组查阅，禁止外传。",
        verification="pending", first_published_at=now - timedelta(days=1), occurred_at=now - timedelta(days=1),
        effective_at=None, change_type="major_research",
        facts=[{"id": "fact-6", "statement": "第一批芯片流片已回片，内部测试数据仅限项目组查阅。", "evidenceIds": ["evd-9"], "verification": "pending"}],
        unresolved=["流片测试数据尚待项目组确认。"],
        evidence_rows=[(evd9, "support", "工程团队内部纪要")],
        score_e=0.6, hours_since_change=24.0, owner_id="usr_eng",
    )
    if db.scalar(select(ObjectACL).where(ObjectACL.object_type == "event", ObjectACL.object_id == "evt-5", ObjectACL.user_id == "usr_eng")) is None:
        db.add(ObjectACL(object_type="event", object_id="evt-5", user_id="usr_eng", effect="allow"))

    # Topic with auto matching, manual exclusion and manual inclusion
    topic = db.get(Topic, "topic-inference-cost")
    if topic is None:
        topic = Topic(
            id="topic-inference-cost",
            name="推理成本",
            description="跟踪推理价格、成本与批处理调度的变化；演示专题。",
            question="推理单价变化是否会改变产品团队的批处理成本结构？",
            include={"keywords": ["价格", "成本", "降价", "token"], "entityIds": ["ent-baihuayun"]},
            exclude=["招聘"],
            scope_id="company",
            classification="internal",
            owner_id="usr_analyst",
            pinned_conclusion="云舟按量计费单价下调 20% 仅代表同口径单价变化，不代表总成本下降。",
            review_date=now + timedelta(days=7),
            archived=False,
        )
        db.add(topic)
        db.flush()
    for event_id, excluded, reason in [
        ("evt-2", True, "产品发布不属于推理成本专题（手工排除优先）"),
        ("evt-4", False, "人工收录：批处理推理调度研究"),
    ]:
        existing = db.scalar(select(TopicEvent).where(TopicEvent.topic_id == topic.id, TopicEvent.event_id == event_id))
        if existing is None:
            db.add(TopicEvent(topic_id=topic.id, event_id=event_id, mode="manual", excluded=excluded, reason=reason))

    # Profiles and impacts
    profile = db.get(Profile, "profile-product")
    if profile is None:
        profile = Profile(
            id="profile-product",
            scope_id="team-product",
            classification="internal",
            name="产品团队：推理成本与批处理",
            status="active",
            owner_id="usr_analyst",
            current_revision_id="prf-rev-1",
            current_revision=1,
        )
        db.add(profile)
        db.flush()
        db.add(
            ProfileRevision(
                id="prf-rev-1",
                profile_id=profile.id,
                rev=1,
                focus="云舟推理服务价格变化对产品团队批处理任务的影响",
                dependencies={"products": ["云舟", "批处理"], "vendors": ["白桦云"], "workloads": ["批处理", "在线推理"]},
                region="中国大陆",
                expiry=now + timedelta(days=30),
                restrictions={"externalModelAllowed": False, "note": "演示画像，仅产品团队可见"},
                status="active",
                created_by="usr_analyst",
                reviewed_by="usr_reviewer",
                review_reason="依赖与口径已由另一名审核人核对（演示）。",
            )
        )
        # PostgreSQL enforces the profile-revision foreign key immediately; do not rely
        # on SQLite's default deferred/disabled foreign keys before inserting impacts.
        db.flush()
    impact = db.get(Impact, "imp-demo-1")
    if impact is None:
        db.add(
            Impact(
                id="imp-demo-1",
                event_revision_id="evr-1",
                profile_revision_id="prf-rev-1",
                scope_id="team-product",
                classification="internal",
                hypothesis="若云舟推理单价的调整适用于团队批处理负载，单位任务推理成本可能下降；本判断不推断总成本下降。",
                condition="仅适用于使用云舟按量计费、同区域且计费周期一致的批处理任务。",
                check="核对现行账单的区域、计费周期、实际 token 用量与任务迁移成本。",
                evidence_ids=["evd-1", "evd-2"],
                status="active",
                generated_by="rules",
                model="offline-rules",
                analysis_version="rules-v1",
            )
        )

    # Rules and channels
    channels = [
        Channel(id="chn-inapp-product", kind="in_app", name="产品团队站内通知", scope_id="team-product", enabled=True, approved=True, config={"channel": "in_app"}),
        Channel(id="chn-external-sample", kind="webhook", name="外部 Webhook 示例（未启用）", scope_id="team-product", enabled=False, approved=False, config={"displayHost": "hooks.example.invalid", "note": "演示占位，未配置凭据"}, credential_ref=None),
    ]
    for channel in channels:
        if db.get(Channel, channel.id) is None:
            db.add(channel)
    db.flush()
    rules_data = [
        ("rule-demo-price", "价格变动即时提醒", {"all": [{"field": "action", "op": "eq", "value": "price_change"}], "exclude": [{"field": "keyword", "op": "contains", "value": "招聘"}]}),
        ("rule-demo-score", "高影响分数提醒（score>=75）", {"field": "score", "op": "gte", "value": 75}),
        ("rule-demo-verified", "已核实事件提醒", {"field": "verification", "op": "eq", "value": "verified"}),
        ("rule-demo-no-hiring", "高影响但排除招聘", {"all": [{"field": "score", "op": "gte", "value": 60}], "exclude": [{"field": "keyword", "op": "contains", "value": "招聘"}]}),
    ]
    for rule_id, name, predicate in rules_data:
        if db.get(Rule, rule_id) is None:
            rule = Rule(
                id=rule_id,
                name=name,
                owner_id="usr_analyst",
                scope_id="team-product",
                classification="internal",
                mode="event",
                predicate=predicate,
                destinations=[{"kind": "in_app", "type": "in_app", "channelId": "chn-inapp-product", "label": "站内通知"}],
                timezone="Asia/Shanghai",
                quiet={"from": "22:00", "to": "08:00"},
                daily_limit=10,
                enabled=True,
                status="enabled",
                version=1,
            )
            db.add(rule)
            db.flush()
            db.add(RuleRevision(rule_id=rule.id, rev=1, predicate=predicate, destinations=rule.destinations, changed_by="usr_analyst"))

    # Inbox samples
    inbox_samples = [
        ("inb-demo-analyst-todo", "usr_analyst", "todo", "待处理：评估云舟价格变更对批处理的影响", "任务已分派给你，请在到期前给出结论与依据。", "seed:inbox:analyst:todo", "tsk-demo-assigned", "evt-1", "evr-1", None, None, None),
        ("inb-demo-analyst-mention", "usr_analyst", "mention", "提及：请确认批处理影响假设", "产品负责人 在产品团队周报草稿评论中提到了你。", "seed:inbox:analyst:mention", None, "evt-1", "evr-1", None, None, None),
        ("inb-demo-employee-update", "usr_employee", "update", "新事件：白桦云发布云舟 2.0 推理引擎", "该事件已核实并由产品团队精选。", "seed:inbox:employee:update", None, "evt-2", "evr-2", None, None, None),
    ]
    for iid, uid, kind, title, body, dedupe, task_id, event_id, rev_id, rule_id, delivery_id, reason in inbox_samples:
        if db.get(InboxItem, iid) is None and db.scalar(select(InboxItem).where(InboxItem.dedupe_key == dedupe)) is None:
            db.add(InboxItem(id=iid, user_id=uid, kind=kind, title=title, body=body, dedupe_key=dedupe, task_id=task_id, event_id=event_id, event_revision_id=rev_id, rule_id=rule_id, delivery_id=delivery_id, reason=reason or {}))

    # Tasks
    task_defs = [
        dict(id="tsk-demo-open", title="核实云舟新价格适用区域", description="完成标准：核对公告区域、计费周期，并给出是否影响产品团队的结论。", event_id="evt-1", event_revision_id="evr-1", creator_id="usr_lead", assignee_id=None, assignee_role="employee", due_at=now + timedelta(days=2), status="open", outcome=None, conclusion=None, evidence_ids=[], blocked_reason=None, version=1),
        dict(id="tsk-demo-assigned", title="评估云舟价格变更对批处理的影响", description="完成标准：结合画像给出条件化影响，标注不推断总成本。", event_id="evt-1", event_revision_id="evr-1", creator_id="usr_lead", assignee_id="usr_analyst", assignee_role="analyst", due_at=now + timedelta(days=3), status="open", outcome=None, conclusion=None, evidence_ids=[], blocked_reason=None, version=1),
        dict(id="tsk-demo-done", title="核对云舟公告原文与价格口径", description="完成标准：确认证据版本与价格口径。", event_id="evt-1", event_revision_id="evr-1", creator_id="usr_lead", assignee_id="usr_analyst", assignee_role="analyst", due_at=now - timedelta(days=1), status="done", outcome="adopt", conclusion="已核对：按量计费单价下调 20%，同区域同口径，不代表总成本下降。", evidence_ids=["evd-1", "evd-2"], blocked_reason=None, version=2),
    ]
    for data in task_defs:
        if db.get(Task, data["id"]) is None:
            task = Task(scope_id="team-product", classification="internal", **data)
            db.add(task)
            db.flush()
            db.add(TaskHistory(task_id=task.id, actor_id=task.creator_id, action="created", before={}, after={"status": "open", "title": task.title, "assigneeId": task.assignee_id}, reason="演示种子"))
            if task.assignee_id:
                db.add(TaskHistory(task_id=task.id, actor_id=task.creator_id, action="assigned", before={}, after={"assigneeId": task.assignee_id}, reason="演示种子分派"))
            if task.status == "done":
                db.add(TaskHistory(task_id=task.id, actor_id=task.assignee_id, action="done", before={"status": "open"}, after={"status": "done", "conclusion": task.conclusion, "evidenceIds": task.evidence_ids, "outcome": task.outcome}, reason="演示种子"))

    # Templates, reports, schedules
    templates = [
        ("rtpl-weekly", "团队周报", "weekly", [{"key": "summary", "title": "摘要"}, {"key": "changes", "title": "关键变化"}, {"key": "impacts", "title": "影响与假设"}, {"key": "actions", "title": "待办"}, {"key": "sources", "title": "来源与缺口"}]),
        ("rtpl-daily", "每日简报", "daily", [{"key": "summary", "title": "摘要"}, {"key": "changes", "title": "三条重点变化"}, {"key": "sources", "title": "来源与缺口"}]),
        ("rtpl-monthly", "月度研究", "monthly", [{"key": "summary", "title": "摘要"}, {"key": "trends", "title": "趋势与反例"}, {"key": "impacts", "title": "影响与假设"}, {"key": "sources", "title": "来源与缺口"}]),
    ]
    for tid, name, kind, sections in templates:
        if db.get(ReportTemplate, tid) is None:
            db.add(ReportTemplate(id=tid, name=name, kind=kind, sections=sections, scope_id="company"))
    # Reports reference templates by FK; flush them before inserting seeded reports.
    db.flush()

    if db.get(Report, "rpt-demo-draft") is None:
        draft_sections = [
            {"key": "summary", "title": "摘要", "body": "本周关注云舟推理 API 价格调整及其对批处理任务的潜在影响。"},
            {"key": "changes", "title": "关键变化", "body": "白桦云公告云舟推理 API 按量计费单价下调 20%（中国大陆区域，同口径）。"},
            {"key": "impacts", "title": "影响与假设", "body": "若团队批处理负载使用同区域、同计费周期的云舟推理服务，单位任务成本可能下降；不推断总成本下降。"},
            {"key": "actions", "title": "待办", "body": "核对现行账单与任务迁移成本，由分析员在任务中给出结论。"},
            {"key": "sources", "title": "来源与缺口", "body": "已引用公告原文与转载；社区讨论为 link_only，仅保留链接。"},
        ]
        report = Report(id="rpt-demo-draft", title="产品团队周报（草稿）", kind="weekly", scope_id="team-product", classification="internal", owner_id="usr_analyst", template_id="rtpl-weekly", status="draft", current_edition_id="rpe-demo-draft-1", cutoff=now)
        db.add(report)
        db.flush()
        db.add(ReportEdition(id="rpe-demo-draft-1", report_id=report.id, rev=1, title=report.title, sections=draft_sections, input_refs=[{"type": "event", "id": "evt-1"}, {"type": "evidence", "id": "evd-1"}], status="draft", author_id="usr_analyst", approver_id=None, audience_scope_id="team-product", audience_classification="internal", version=1))

    if db.get(Report, "rpt-demo-published") is None:
        pub_sections = [
            {"key": "summary", "title": "摘要", "body": "云舟推理 API 同口径单价下调 20%，仅适用于中国大陆按量计费。"},
            {"key": "changes", "title": "关键变化", "body": "白桦云官方公告与转载同属一个来源族，事件保留三条证据但独立出处为 1。"},
            {"key": "impacts", "title": "影响与假设", "body": "产品团队批处理任务在满足计费口径时可评估单位成本变化；不推断总成本下降。"},
            {"key": "sources", "title": "来源与缺口", "body": "官方公告（licensed_full）与媒体转载（excerpt）；社区讨论（link_only）仅保留链接。"},
        ]
        pub_time = now - timedelta(days=2)
        report = Report(id="rpt-demo-published", title="产品团队周报：推理成本观察", kind="weekly", scope_id="team-product", classification="internal", owner_id="usr_analyst", template_id="rtpl-weekly", status="published", current_edition_id="rpe-demo-pub-1", cutoff=now - timedelta(days=2))
        db.add(report)
        db.flush()
        db.add(ReportEdition(id="rpe-demo-pub-1", report_id=report.id, rev=1, title=report.title, sections=pub_sections, input_refs=[{"type": "event", "id": "evt-1"}, {"type": "evidence", "id": "evd-1"}], status="published", author_id="usr_analyst", approver_id="usr_reviewer", audience_scope_id="team-product", audience_classification="internal", published_at=pub_time, watermark=f"产品与商业团队/internal/v1/{pub_time.isoformat()}/analyst@frontier.local", version=1))

    if db.get(ReportSchedule, "sch-demo-weekly") is None and db.get(Report, "rpt-demo-draft") is not None:
        db.add(ReportSchedule(id="sch-demo-weekly", report_id="rpt-demo-draft", cadence="weekly", timezone="Asia/Shanghai", window_key=None, next_run_at=now + timedelta(days=3), enabled=True, scope_id="team-product"))

    # Personal workspace samples
    analyst_scope = db.scalar(select(Scope).where(Scope.kind == "personal", Scope.owner_id == "usr_analyst"))
    if analyst_scope is None:
        analyst_scope = Scope(id="personal-usr_analyst", name="产品分析员 的个人空间", kind="personal", owner_id="usr_analyst", description="个人收藏、历史与私有快照")
        db.add(analyst_scope)
    if db.get(Collection, "col-demo-inference") is None:
        db.add(Collection(id="col-demo-inference", user_id="usr_analyst", name="推理成本观察", description="演示收藏夹"))
        db.flush()
        db.add(CollectionItem(id="ci-demo-1", collection_id="col-demo-inference", user_id="usr_analyst", event_id="evt-1", note="关注同口径单价与生效日"))
    if db.get(SavedView, "view-demo-price") is None:
        db.add(SavedView(id="view-demo-price", user_id="usr_analyst", name="高影响价格信号", kind="search", query={"q": "价格", "sort": "importance", "filters": {}}, snapshot={"scopeId": "team-product"}))
    for wid, uid, target_type, target_id, mode, label in [
        ("wat-demo-analyst-entity", "usr_analyst", "entity", "ent-baihuayun", "both", "白桦云"),
        ("wat-demo-employee-entity", "usr_employee", "entity", "ent-baihuayun", "feed", "白桦云"),
    ]:
        if db.get(Watch, wid) is None:
            db.add(Watch(id=wid, user_id=uid, target_type=target_type, target_id=target_id, mode=mode, label=label))
    if db.get(Reading, "rdg-demo-analyst-2") is None:
        db.add(Reading(id="rdg-demo-analyst-2", user_id="usr_analyst", event_id="evt-2", read_rev=1, read_at=now - timedelta(hours=4)))

    # Audit samples and a completed job
    if db.scalar(select(AuditLog).where(AuditLog.action == "seed.demo", AuditLog.object_id == "demo")) is None:
        audit(db, actor_id="usr_admin", action="seed.demo", object_type="system", object_id="demo", scope_id="company", result="ok", diff={"scenario": "白桦云/云舟（虚构演示）", "version": "demo-v1", "noExternalCalls": True})
    if db.scalar(select(AuditLog).where(AuditLog.action == "rule.create", AuditLog.object_id == "rule-demo-price")) is None:
        audit(db, actor_id="usr_analyst", action="rule.create", object_type="rule", object_id="rule-demo-price", scope_id="team-product", result="ok", diff={"name": "价格变动即时提醒", "version": 1, "destinations": "in_app"})
    if db.get(Job, "job-demo-seed") is None:
        db.add(Job(id="job-demo-seed", kind="seed.demo", status="succeeded", payload={"demo": True}, result={"events": 5, "posts": 9, "deferredExternal": True}, progress="completed", scope_id="company", created_by="usr_admin"))

    db.commit()
    return {
        "companyId": company.id,
        "users": [u.email for u in users.values()],
        "events": 5,
        "demoPasswordHint": "See project docs/seed configuration; password is not logged.",
    }


def run_seed(
    db: Optional[DBSession] = None,
    *,
    allow_default_admin: Optional[bool] = None,
    admin_password: Optional[str] = None,
    admin_email: Optional[str] = None,
    demo_data: Optional[bool] = None,
) -> dict:
    """CLI / startup seed entry point.

    Creates the default company; creates the default admin only when explicitly allowed by
    FSR_ALLOW_DEFAULT_ADMIN=1 or FSR_ADMIN_PASSWORD; creates fictional demo data only when
    FSR_DEMO_DATA=1.
    """
    from .db import SessionLocal

    settings = get_settings()
    allow_admin = settings.allow_default_admin if allow_default_admin is None else bool(allow_default_admin)
    password = settings.admin_password if admin_password is None else admin_password
    email = settings.admin_email if admin_email is None else admin_email
    own_session = db is None
    session = db or SessionLocal()
    try:
        company = ensure_default_company(session)
        summary: dict = {"companyId": company.id, "demoSeeded": False, "adminCreated": False}
        from .services.runtime_policy import demo_data_enabled

        demo_on = demo_data_enabled(session) if demo_data is None else bool(demo_data)
        if demo_on:
            seed_demo(session)
            summary["demoSeeded"] = True
        admin = None
        if allow_admin or password:
            admin = ensure_default_admin(session, password, email)
        session.commit()
        if admin is not None:
            summary["adminCreated"] = True
            summary["adminEmail"] = admin.email
        return summary
    finally:
        if own_session:
            session.close()


if __name__ == "__main__":
    run_seed()
