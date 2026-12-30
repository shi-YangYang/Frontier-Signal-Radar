from __future__ import annotations

from datetime import datetime
from typing import Optional, Set

from fastapi import Depends
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session as DBSession

from .db import get_db, utcnow
from .models import Grant, Membership, ObjectACL, Scope, User
from .security import ApiError, get_current_user

ROLE_ACTIONS = {
    "employee": {"read", "ask", "comment", "submit", "task:create", "task:update", "task:claim", "report:draft", "rule:own"},
    "analyst": {"read", "ask", "comment", "submit", "task:create", "task:update", "task:claim", "report:draft", "rule:own", "source:manage", "event:edit", "topic:edit", "profile:draft", "review:propose", "monitor:manage"},
    "reviewer": {"read", "ask", "comment", "submit", "task:create", "task:update", "task:claim", "report:draft", "rule:own", "source:manage", "event:edit", "topic:edit", "profile:draft", "review:propose", "monitor:manage", "review:decide", "report:publish", "report:withdraw", "report:correct", "rule:approve"},
    "team_lead": {"read", "ask", "comment", "submit", "task:create", "task:update", "task:claim", "report:draft", "rule:own", "source:manage", "event:edit", "topic:edit", "profile:draft", "review:propose", "monitor:manage", "review:decide", "report:publish", "report:withdraw", "report:correct", "rule:approve", "team:manage", "task:assign"},
}

ADMIN_ACTIONS = {
    "admin:policy",
    "admin:channel",
    "admin:model",
    "admin:source",
    "admin:backup",
    "admin:ops",
    "admin:user",
    "audit:read",
}


def is_active(user: User) -> bool:
    return user is not None and user.status == "active"


def is_global_admin(user: User) -> bool:
    return "admin" in (user.roles or [])


def is_auditor(user: User) -> bool:
    return "auditor" in (user.roles or []) or is_global_admin(user)


def _not_expired(until: Optional[datetime]) -> bool:
    if until is None:
        return True
    now = utcnow()
    if until.tzinfo is None:
        until = until.replace(tzinfo=now.tzinfo)
    return until > now


def scope_ancestors(db: DBSession, scope_id: str) -> list[Scope]:
    result: list[Scope] = []
    seen: Set[str] = set()
    current_id: Optional[str] = scope_id
    while current_id and current_id not in seen:
        seen.add(current_id)
        scope = db.get(Scope, current_id)
        if scope is None:
            break
        result.append(scope)
        current_id = scope.parent_id
    return result


def user_memberships(db: DBSession, user_id: str) -> list[Membership]:
    return list(db.scalars(select(Membership).where(Membership.user_id == user_id)).all())


def user_roles(db: DBSession, user: User, scope_id: Optional[str] = None) -> Set[str]:
    roles = set(user.roles or [])
    for m in user_memberships(db, user.id):
        if scope_id is None or m.scope_id == scope_id:
            roles.add(m.role)
    return roles


def member_scope_ids(db: DBSession, user_id: str) -> Set[str]:
    return {m.scope_id for m in user_memberships(db, user_id)}


def _non_company_scope_ancestors(db: DBSession, scope_id: str) -> Set[str]:
    return {s.id for s in scope_ancestors(db, scope_id) if s.kind != "company"}


def visible_scope_ids(db: DBSession, user: User) -> Set[str]:
    """Scopes whose non-restricted objects this user may read.

    Company scopes are visible to every member of the organization tree (for company-wide
    internal content). Team/project scopes require membership in that scope or in a
    non-company ancestor scope — company-only membership never grants team/project access.
    """
    if not is_active(user):
        return set()
    ids: Set[str] = set()
    direct = member_scope_ids(db, user.id)
    for scope in db.scalars(select(Scope)).all():
        if has_scope_membership(db, user, scope.id):
            ids.add(scope.id)
    for scope in db.scalars(select(Scope).where(Scope.kind == "personal", Scope.owner_id == user.id)).all():
        ids.add(scope.id)
    # Explicit active read grants extend visibility to the granted scope (and its ancestors).
    now = utcnow()
    grants = db.scalars(select(Grant).where(Grant.user_id == user.id, Grant.effect == "allow")).all()
    for grant in grants:
        until = grant.until
        if until is not None:
            if until.tzinfo is None:
                until = until.replace(tzinfo=now.tzinfo)
            if until <= now:
                continue
        if grant.action == "read":
            ids.add(grant.scope_id)
    return ids


def has_scope_membership(db: DBSession, user: User, scope_id: str) -> bool:
    """Whether the user belongs to this scope's audience tree.

    - company: any membership anywhere in the organization tree is an org membership;
    - team/project: direct membership in the scope, or membership in a non-company
      ancestor scope (e.g. an engineering-team member may read its project). A company-only
      admin/auditor is NOT a member of child team/project scopes.
    - personal: only the owner.
    """
    scope = db.get(Scope, scope_id)
    if scope is None:
        return False
    direct = member_scope_ids(db, user.id)
    if scope.kind == "personal":
        return scope.owner_id == user.id
    if scope.kind == "company":
        if scope.id in direct:
            return True
        for sid in direct:
            member_scope = db.get(Scope, sid)
            if member_scope is None:
                continue
            if any(s.id == scope.id for s in scope_ancestors(db, sid)):
                return True
        return False
    if scope.id in direct:
        return True
    allowed = _non_company_scope_ancestors(db, scope.id)
    return bool(direct & allowed)


def _grant_decision(db: DBSession, user_id: str, scope_ids: Set[str], action: str) -> Optional[str]:
    grants = db.scalars(
        select(Grant).where(Grant.user_id == user_id, Grant.scope_id.in_(scope_ids))
    ).all()
    decision = None
    for grant in grants:
        if grant.action == action and _not_expired(grant.until):
            if grant.effect == "deny":
                return "deny"
            decision = "allow"
    return decision


def _object_acl(db: DBSession, object_type: str, object_id: str, user_id: str) -> Optional[str]:
    rows = db.scalars(
        select(ObjectACL).where(
            ObjectACL.object_type == object_type,
            ObjectACL.object_id == object_id,
            ObjectACL.user_id == user_id,
        )
    ).all()
    if any(r.effect == "deny" for r in rows):
        return "deny"
    if any(r.effect == "allow" for r in rows):
        return "allow"
    return None


def can_read(
    db: DBSession,
    user: User,
    *,
    scope_id: str,
    classification: str = "internal",
    owner_id: Optional[str] = None,
    object_type: Optional[str] = None,
    object_id: Optional[str] = None,
) -> bool:
    """Single source of truth for object read authorization."""
    if not is_active(user):
        return False
    if object_type and object_id:
        acl = _object_acl(db, object_type, object_id, user.id)
        if acl == "deny":
            return False
        if acl == "allow":
            return True
    scopes = scope_ancestors(db, scope_id)
    if not scopes:
        return False
    scope = scopes[0]
    scope_ids = {s.id for s in scopes}
    grant = _grant_decision(db, user.id, scope_ids, "read")
    if grant == "deny":
        return False
    if scope.kind == "personal":
        return scope.owner_id == user.id or owner_id == user.id
    if grant == "allow":
        return True
    if scope.kind == "company":
        if classification == "restricted":
            return False
        # Any member of the organization's scope tree (team/project under the company)
        # is an organization member and can read company-wide internal objects. This
        # matches visible_scope_ids/readable_condition, which include ancestor scopes.
        return scope.id in visible_scope_ids(db, user)
    # team / project scopes are membership boundaries
    return has_scope_membership(db, user, scope.id)


def can_action(db: DBSession, user: User, scope_id: Optional[str], action: str) -> bool:
    if not is_active(user):
        return False
    global_roles = set(user.roles or [])
    if action in ADMIN_ACTIONS:
        return "admin" in global_roles or ("auditor" in global_roles and action == "audit:read")
    if scope_id is None:
        return action in {"ask", "comment", "submit", "task:create", "rule:own"}
    ancestors = scope_ancestors(db, scope_id)
    target_scope = ancestors[0] if ancestors else None
    if target_scope is not None and target_scope.kind == "company":
        action_scope_ids = {target_scope.id}
    elif target_scope is not None and target_scope.kind == "personal":
        action_scope_ids = set()
    else:
        action_scope_ids = {s.id for s in ancestors if s.kind != "company"}
    scope_ids = {s.id for s in ancestors}
    grant = _grant_decision(db, user.id, scope_ids, action)
    if grant == "deny":
        return False
    if grant == "allow":
        return True
    memberships = [m for m in user_memberships(db, user.id) if m.scope_id in action_scope_ids]
    if target_scope is not None and target_scope.kind == "personal" and target_scope.owner_id == user.id:
        memberships = [m for m in user_memberships(db, user.id) if m.scope_id == target_scope.id]
    if not memberships:
        return "admin" in global_roles and action in {"admin:source", "admin:channel", "admin:model"}
    roles = {m.role for m in memberships} | global_roles
    allowed: Set[str] = set()
    for role in roles:
        allowed |= ROLE_ACTIONS.get(role, set())
    if "admin" in global_roles:
        allowed |= ADMIN_ACTIONS
    return action in allowed


def require_scope_action(db: DBSession, user: User, scope_id: str, action: str) -> None:
    if not can_action(db, user, scope_id, action):
        raise ApiError(403, "FORBIDDEN", "无执行该操作的权限。")


def require_read(
    db: DBSession,
    user: User,
    *,
    scope_id: str,
    classification: str = "internal",
    owner_id: Optional[str] = None,
    object_type: Optional[str] = None,
    object_id: Optional[str] = None,
) -> None:
    if not can_read(
        db,
        user,
        scope_id=scope_id,
        classification=classification,
        owner_id=owner_id,
        object_type=object_type,
        object_id=object_id,
    ):
        # Do not leak existence or scope.
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")


def readable_condition(model, db: DBSession, user: User, object_type: Optional[str] = None):
    """SQLAlchemy condition matching can_read for list/search queries."""
    if not is_active(user):
        return model.id == "__never__"
    classification_attr = getattr(model, "classification", None)
    visible = visible_scope_ids(db, user)
    acl_stmt = select(ObjectACL).where(ObjectACL.user_id == user.id)
    if object_type:
        acl_stmt = acl_stmt.where(ObjectACL.object_type == object_type)
    acl_rows = db.scalars(acl_stmt).all()
    allow_ids = {r.object_id for r in acl_rows if r.effect == "allow"}
    deny_ids = {r.object_id for r in acl_rows if r.effect == "deny"}
    if not visible and not allow_ids:
        return model.id == "__never__"
    company_ids = set(
        db.scalars(select(Scope.id).where(Scope.kind == "company")).all()
    )
    non_company_visible = visible - company_ids
    # Company-scope internal objects are readable by members of that company tree.
    company_readable = visible & company_ids
    allowed_company_restricted = set()
    for scope_id in company_readable:
        if _grant_decision(db, user.id, {scope_id}, "read") == "allow":
            allowed_company_restricted.add(scope_id)
    if classification_attr is not None:
        clauses = [
            and_(model.scope_id.in_(company_readable), model.classification == "internal"),
            and_(model.scope_id.in_(non_company_visible)),
        ]
        if allowed_company_restricted:
            clauses.append(model.scope_id.in_(allowed_company_restricted))
    else:
        # Some organizational objects (packs, templates) have no classification column;
        # visibility is entirely scope-based.
        clauses = [model.scope_id.in_(visible)]
    if allow_ids:
        # Explicit per-object ACL allow mirrors can_read's early return.
        clauses.append(model.id.in_(allow_ids))
    condition = or_(*clauses)
    if deny_ids:
        condition = and_(condition, ~model.id.in_(deny_ids))
    return condition


def default_scope_id(db: DBSession, user: Optional[User] = None) -> Optional[str]:
    scope = db.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))
    return scope.id if scope else None
