from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, new_id, utcnow


def _id(prefix: str):
    return new_id(prefix)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# ---------------------------------------------------------------------------
# Identity, scopes, policy
# ---------------------------------------------------------------------------


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("usr"))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|disabled
    roles: Mapped[list] = mapped_column(JSON, default=list, nullable=False)  # global: admin, auditor
    issuer: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    subject: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    policy_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_user_issuer_subject"),)


class Session(TimestampMixin, Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("ses"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Scope(TimestampMixin, Base):
    __tablename__ = "scopes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # company|team|project|personal
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("scopes.id"), nullable=True, index=True)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Membership(TimestampMixin, Base):
    __tablename__ = "memberships"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("mem"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="employee", nullable=False)
    is_responsible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "scope_id", "role", name="uq_membership_user_scope_role"),)


class Grant(TimestampMixin, Base):
    __tablename__ = "grants"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("grt"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    effect: Mapped[str] = mapped_column(String(16), default="allow", nullable=False)  # allow|deny
    until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ObjectACL(TimestampMixin, Base):
    """Per-object ACL used for restricted company-scope content or private overrides."""

    __tablename__ = "object_acl"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("acl"))
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    effect: Mapped[str] = mapped_column(String(16), default="allow", nullable=False)
    __table_args__ = (UniqueConstraint("object_type", "object_id", "user_id", name="uq_acl_object_user"),)


# ---------------------------------------------------------------------------
# Sources, posts, evidence
# ---------------------------------------------------------------------------


class Source(TimestampMixin, Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("src"))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # rss|json_api|web_diff|manual
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(512), nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    rights: Mapped[str] = mapped_column(String(20), default="excerpt", nullable=False)
    schedule_seconds: Mapped[int] = mapped_column(Integer, default=3600, nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|paused|error
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    cursor: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    health_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    __table_args__ = (
        UniqueConstraint("scope_id", "provider", "normalized_key", name="uq_source_scope_provider_key"),
        Index("ix_source_state_schedule", "state", "schedule_seconds"),
    )


class SourcePack(TimestampMixin, Base):
    __tablename__ = "source_packs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("pack"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("scope_id", "name", name="uq_pack_scope_name"),)


class PackSource(TimestampMixin, Base):
    __tablename__ = "pack_sources"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("psrc"))
    pack_id: Mapped[str] = mapped_column(ForeignKey("source_packs.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    __table_args__ = (UniqueConstraint("pack_id", "source_id", name="uq_pack_source"),)


class PollRun(TimestampMixin, Base):
    __tablename__ = "poll_runs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("prun"))
    source_id: Mapped[Optional[str]] = mapped_column(ForeignKey("sources.id"), nullable=True, index=True)
    run_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    cursor_before: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    cursor_after: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    counts: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    suppress_delivery: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    lease_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Post(TimestampMixin, Base):
    __tablename__ = "posts"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("post"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    canonical_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="zh", nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content_level: Mapped[str] = mapped_column(String(20), default="excerpt", nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    is_historical: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    author_username: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    author_user_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    origin_family: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    current_rev: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    raw: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_post_source_external"),
        Index("ix_post_scope_published", "scope_id", "published_at"),
    )


class PostRevision(TimestampMixin, Base):
    __tablename__ = "post_revisions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("prev"))
    post_id: Mapped[str] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    change_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (UniqueConstraint("post_id", "rev", name="uq_post_rev"),)


class Evidence(TimestampMixin, Base):
    __tablename__ = "evidence"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("evd"))
    post_revision_id: Mapped[str] = mapped_column(ForeignKey("post_revisions.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[str] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    origin_family: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    locator: Mapped[str] = mapped_column(String(512), default="content", nullable=False)
    quote: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rights: Mapped[str] = mapped_column(String(20), default="excerpt", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|expired|retracted
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    digest: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# Entities, events, reviews
# ---------------------------------------------------------------------------


class Entity(TimestampMixin, Base):
    __tablename__ = "entities"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("ent"))
    type: Mapped[str] = mapped_column(String(20), nullable=False)  # company|product|person|topic
    canonical_name: Mapped[str] = mapped_column(String(200), nullable=False)
    domain: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    qualifiers: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("entities.id"), nullable=True, index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    __table_args__ = (Index("ix_entity_scope_type_name", "scope_id", "type", "canonical_name"),)


class EntityAlias(TimestampMixin, Base):
    __tablename__ = "entity_aliases"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("eal"))
    entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    language: Mapped[str] = mapped_column(String(16), default="zh", nullable=False)
    __table_args__ = (UniqueConstraint("entity_id", "alias", name="uq_entity_alias"),)


class EntityRelation(TimestampMixin, Base):
    __tablename__ = "entity_relations"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("erel"))
    from_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), index=True)
    to_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # owns|competitor|product|alias
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Event(TimestampMixin, Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("evt"))
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    object: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    subject_entity_id: Mapped[Optional[str]] = mapped_column(ForeignKey("entities.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    headline: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verification: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    score_components: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    scoring_version: Mapped[str] = mapped_column(String(20), default="v1", nullable=False)
    occurred_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    occurred_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_rev: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    merged_into_id: Mapped[Optional[str]] = mapped_column(ForeignKey("events.id"), nullable=True)
    change_type: Mapped[str] = mapped_column(String(40), default="official_release", nullable=False)
    source_kind: Mapped[str] = mapped_column(String(20), default="collected", nullable=False)
    __table_args__ = (
        Index("ix_event_scope_status_time", "scope_id", "status", "first_published_at"),
        Index("ix_event_scope_verification", "scope_id", "verification"),
    )


class EventRevision(TimestampMixin, Base):
    __tablename__ = "event_revisions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("evr"))
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, nullable=False)
    headline: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    facts: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    unresolved: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    score_components: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    verification: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    change_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    __table_args__ = (UniqueConstraint("event_id", "rev", name="uq_event_rev"),)


class EventEvidence(TimestampMixin, Base):
    __tablename__ = "event_evidence"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("eve"))
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    event_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("event_revisions.id"), nullable=True, index=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id", ondelete="CASCADE"), index=True)
    assertion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stance: Mapped[str] = mapped_column(String(20), default="support", nullable=False)  # support|dispute
    locator: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)


class Claim(TimestampMixin, Base):
    __tablename__ = "claims"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("clm"))
    event_revision_id: Mapped[str] = mapped_column(ForeignKey("event_revisions.id", ondelete="CASCADE"), index=True)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="fact", nullable=False)  # fact|assumption
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    verification: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)


class Review(TimestampMixin, Base):
    __tablename__ = "reviews"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rev"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # merge|split|correction|entity|profile|report
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_rev: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    target_rev: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reason: Mapped[Text] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    reviewer_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    decision_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    before: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    after: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("ix_review_scope_status", "scope_id", "status"),)


class EventMapping(TimestampMixin, Base):
    __tablename__ = "event_mappings"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("map"))
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # merge|split
    source_event_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    target_event_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    review_id: Mapped[Optional[str]] = mapped_column(ForeignKey("reviews.id"), nullable=True)
    actor_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


# ---------------------------------------------------------------------------
# Topics, profiles, monitors, research
# ---------------------------------------------------------------------------


class Topic(TimestampMixin, Base):
    __tablename__ = "topics"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("top"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    question: Mapped[str] = mapped_column(Text, default="", nullable=False)
    include: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    exclude: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    pinned_conclusion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    review_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class TopicEvent(TimestampMixin, Base):
    __tablename__ = "topic_events"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("tev"))
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="auto", nullable=False)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("topic_id", "event_id", name="uq_topic_event"),)


class Watch(TimestampMixin, Base):
    __tablename__ = "watches"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("wat"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    target_type: Mapped[str] = mapped_column(String(20), nullable=False)  # event|topic|entity|source|keyword
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="feed", nullable=False)  # feed|notify|both
    label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    __table_args__ = (UniqueConstraint("user_id", "target_type", "target_id", name="uq_watch_target"),)


class Profile(TimestampMixin, Base):
    __tablename__ = "profiles"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("prf"))
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    current_revision_id: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    current_revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ProfileRevision(TimestampMixin, Base):
    __tablename__ = "profile_revisions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("prr"))
    profile_id: Mapped[str] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, nullable=False)
    focus: Mapped[str] = mapped_column(Text, default="", nullable=False)
    dependencies: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    region: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    expiry: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    restrictions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    review_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("profile_id", "rev", name="uq_profile_rev"),)


class Impact(TimestampMixin, Base):
    __tablename__ = "impacts"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("imp"))
    event_revision_id: Mapped[str] = mapped_column(ForeignKey("event_revisions.id"), nullable=False, index=True)
    profile_revision_id: Mapped[str] = mapped_column(ForeignKey("profile_revisions.id"), nullable=False, index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    check: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    generated_by: Mapped[str] = mapped_column(String(32), default="rules", nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="offline-rules", nullable=False)
    analysis_version: Mapped[str] = mapped_column(String(20), default="v1", nullable=False)


class Monitor(TimestampMixin, Base):
    __tablename__ = "monitors"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("mon"))
    entity_id: Mapped[Optional[str]] = mapped_column(ForeignKey("entities.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    product_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    regions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    currencies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    dimensions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    sources: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    frequency: Mapped[str] = mapped_column(String(32), default="daily", nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Observation(TimestampMixin, Base):
    __tablename__ = "observations"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("obs"))
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    numeric_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    region: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    billing_period: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    tax_inclusive: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    source_revision_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class MonitorDiff(TimestampMixin, Base):
    __tablename__ = "monitor_diffs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("dif"))
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    change_type: Mapped[str] = mapped_column(String(40), default="price", nullable=False)
    old_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    new_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    old_numeric: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    new_numeric: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    scope_desc: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    effective_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    comparable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_id: Mapped[Optional[str]] = mapped_column(ForeignKey("evidence.id"), nullable=True)


class Submission(TimestampMixin, Base):
    __tablename__ = "submissions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("sub"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    channel: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    linked_event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("events.id"), nullable=True)
    duplicate_of: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)


class Recommendation(TimestampMixin, Base):
    __tablename__ = "recommendations"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rec"))
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False)
    recommender_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)


# ---------------------------------------------------------------------------
# Personal workspace, search, trends
# ---------------------------------------------------------------------------


class Reading(TimestampMixin, Base):
    __tablename__ = "readings"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rdg"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    read_rev: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "event_id", name="uq_reading_user_event"),)


class Collection(TimestampMixin, Base):
    __tablename__ = "collections"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("col"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_collection_user_name"),)


class CollectionItem(TimestampMixin, Base):
    __tablename__ = "collection_items"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("citem"))
    collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    folder: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    __table_args__ = (UniqueConstraint("user_id", "collection_id", "event_id", name="uq_collection_item"),)


class SavedView(TimestampMixin, Base):
    __tablename__ = "saved_views"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("view"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="search", nullable=False)
    query: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Preference(TimestampMixin, Base):
    __tablename__ = "preferences"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("pref"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="zh-CN", nullable=False)
    theme: Mapped[str] = mapped_column(String(16), default="system", nullable=False)
    density: Mapped[str] = mapped_column(String(16), default="comfortable", nullable=False)
    quiet_start: Mapped[Optional[str]] = mapped_column(String(5), default="22:00", nullable=True)
    quiet_end: Mapped[Optional[str]] = mapped_column(String(5), default="08:00", nullable=True)
    digest_mode: Mapped[str] = mapped_column(String(16), default="balanced", nullable=False)
    reduced_topics: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    onboarding_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SearchChunk(TimestampMixin, Base):
    __tablename__ = "search_chunks"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("chk"))
    object_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # post|event|report|task
    object_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    content_level: Mapped[str] = mapped_column(String(20), default="excerpt", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tokens: Mapped[str] = mapped_column(Text, default="", nullable=False)
    embedding_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("object_type", "object_id", "revision", name="uq_search_object_rev"),
        Index("ix_search_scope_type", "scope_id", "object_type"),
    )


class TrendSnapshot(TimestampMixin, Base):
    __tablename__ = "trend_snapshots"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("trd"))
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    window_days: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai", nullable=False)
    params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(40), default="v1", nullable=False)
    coverage: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)


# ---------------------------------------------------------------------------
# AI / research
# ---------------------------------------------------------------------------


class Thread(TimestampMixin, Base):
    __tablename__ = "threads"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("thr"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255), default="研究会话", nullable=False)
    scope_filter: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Answer(TimestampMixin, Base):
    __tablename__ = "answers"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("ans"))
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    short_answer: Mapped[str] = mapped_column(Text, nullable=False)
    basis: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    gaps: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    citations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="answered", nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="offline-rules", nullable=False)
    scope_id: Mapped[Optional[str]] = mapped_column(ForeignKey("scopes.id"), nullable=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)


class AnalysisRun(TimestampMixin, Base):
    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("run"))
    task: Mapped[str] = mapped_column(String(40), nullable=False)  # extract|translate|impact|answer|report
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    input_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="offline-rules", nullable=False)
    prompt_rev: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="succeeded", nullable=False)
    validation: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    cache_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)


class Citation(TimestampMixin, Base):
    __tablename__ = "citations"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("cit"))
    answer_id: Mapped[str] = mapped_column(ForeignKey("answers.id", ondelete="CASCADE"), index=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"), nullable=False)
    evidence_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    locator: Mapped[str] = mapped_column(String(512), default="content", nullable=False)
    quote: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    supported: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ---------------------------------------------------------------------------
# Rules, channels, delivery, inbox
# ---------------------------------------------------------------------------


class Rule(TimestampMixin, Base):
    __tablename__ = "rules"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rul"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="event", nullable=False)  # event|post
    predicate: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    destinations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai", nullable=False)
    quiet: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    daily_limit: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class RuleRevision(TimestampMixin, Base):
    __tablename__ = "rule_revisions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rrv"))
    rule_id: Mapped[str] = mapped_column(ForeignKey("rules.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, nullable=False)
    predicate: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    destinations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    changed_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    __table_args__ = (UniqueConstraint("rule_id", "rev", name="uq_rule_rev"),)


class Channel(TimestampMixin, Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("chn"))
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # in_app|feishu|wecom|dingtalk|email
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    config_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    credential_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Delivery(TimestampMixin, Base):
    __tablename__ = "deliveries"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("dlv"))
    delivery_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    rule_id: Mapped[Optional[str]] = mapped_column(ForeignKey("rules.id"), nullable=True, index=True)
    channel_id: Mapped[Optional[str]] = mapped_column(ForeignKey("channels.id"), nullable=True, index=True)
    recipient_user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("events.id"), nullable=True, index=True)
    event_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("event_revisions.id"), nullable=True)
    event_rev: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    post_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("post_revisions.id"), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="event", nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="alert", nullable=False)  # alert|correction|digest
    state: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    reason: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    scheduled_for: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class DeliveryReceipt(TimestampMixin, Base):
    __tablename__ = "delivery_receipts"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rcp"))
    delivery_id: Mapped[str] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), index=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    receipt: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class InboxItem(TimestampMixin, Base):
    __tablename__ = "inbox_items"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("inb"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24), default="update", nullable=False)  # update|todo|mention|delivery_error
    event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("events.id"), nullable=True)
    event_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("event_revisions.id"), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    delivery_id: Mapped[Optional[str]] = mapped_column(ForeignKey("deliveries.id"), nullable=True)
    rule_id: Mapped[Optional[str]] = mapped_column(ForeignKey("rules.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(160), unique=True, nullable=True)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Collaboration, reports, exports
# ---------------------------------------------------------------------------


class Comment(TimestampMixin, Base):
    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("cmt"))
    object_type: Mapped[str] = mapped_column(String(20), default="event", nullable=False)
    object_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    event_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("event_revisions.id"), nullable=True)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("comments.id"), nullable=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    visibility_scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    mentions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("tsk"))
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    event_id: Mapped[Optional[str]] = mapped_column(ForeignKey("events.id"), nullable=True, index=True)
    event_revision_id: Mapped[Optional[str]] = mapped_column(ForeignKey("event_revisions.id"), nullable=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    creator_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    assignee_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    assignee_role: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    outcome: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # adopt|observe|irrelevant
    conclusion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    blocked_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (Index("ix_task_scope_status_due", "scope_id", "status", "due_at"),)


class TaskHistory(TimestampMixin, Base):
    __tablename__ = "task_history"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("thist"))
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    before: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    after: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class ReportTemplate(TimestampMixin, Base):
    __tablename__ = "report_templates"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rtpl"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="weekly", nullable=False)
    sections: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False)


class Report(TimestampMixin, Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rpt"))
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="weekly", nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False, index=True)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    template_id: Mapped[Optional[str]] = mapped_column(ForeignKey("report_templates.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    current_edition_id: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    cutoff: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ReportEdition(TimestampMixin, Base):
    __tablename__ = "report_editions"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("rpe"))
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    sections: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    input_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    approver_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    audience_scope_id: Mapped[Optional[str]] = mapped_column(ForeignKey("scopes.id"), nullable=True)
    audience_classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    decision_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    merged_into_edition_id: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    watermark: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (UniqueConstraint("report_id", "rev", name="uq_report_rev"),)


class ReportSchedule(TimestampMixin, Base):
    __tablename__ = "report_schedules"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("sch"))
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    cadence: Mapped[str] = mapped_column(String(20), default="weekly", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai", nullable=False)
    window_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False)


class ReportExport(TimestampMixin, Base):
    __tablename__ = "report_exports"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("exp"))
    edition_id: Mapped[str] = mapped_column(ForeignKey("report_editions.id"), nullable=False, index=True)
    format: Mapped[str] = mapped_column(String(16), default="markdown", nullable=False)  # markdown|csv
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    scope_id: Mapped[str] = mapped_column(ForeignKey("scopes.id"), nullable=False)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    watermark: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


# ---------------------------------------------------------------------------
# Ops, audit, jobs, idempotency, backups
# ---------------------------------------------------------------------------


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("aud"))
    actor_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    object_type: Mapped[str] = mapped_column(String(40), nullable=False)
    object_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scope_id: Mapped[Optional[str]] = mapped_column(ForeignKey("scopes.id"), nullable=True, index=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    result: Mapped[str] = mapped_column(String(20), default="ok", nullable=False)
    diff: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("job"))
    kind: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    progress: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scope_id: Mapped[Optional[str]] = mapped_column(ForeignKey("scopes.id"), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    generation: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)


class OutboxEvent(TimestampMixin, Base):
    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("out"))
    topic: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class IdempotencyKey(TimestampMixin, Base):
    __tablename__ = "idempotency_keys"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("idem"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    operation: Mapped[str] = mapped_column(String(80), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    body_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "operation", "key", name="uq_idempotency_user_op_key"),)


class Backup(TimestampMixin, Base):
    __tablename__ = "backups"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("bak"))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="completed", nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checksum: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)


class RestoreDrill(TimestampMixin, Base):
    __tablename__ = "restore_drills"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("drl"))
    backup_id: Mapped[Optional[str]] = mapped_column(ForeignKey("backups.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", nullable=False)
    checks: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    performed_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AppSetting(TimestampMixin, Base):
    __tablename__ = "app_settings"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: _id("set"))
    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    updated_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), nullable=True)
