from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    found_or_404,
    idempotent,
    iso,
    optional_text,
    parse_int,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..config import get_settings
from ..db import get_db, utcnow
from ..domain import has_scope_lead_role, notify_user, reviewers_for_scope
from ..models import (
    Delivery,
    InboxItem,
    Job,
    Membership,
    Scope,
    Task,
    TaskHistory,
    User,
)
from ..policy import can_action, is_active, scope_ancestors, user_memberships, visible_scope_ids
from ..services import oidc as oidc_service
from ..services.oidc import OIDCError
from ..services.runtime_policy import session_cookie_secure
from ..security import (
    ApiError,
    SESSION_COOKIE,
    clear_login_rate,
    check_login_rate,
    clear_session_cookies,
    create_session,
    get_current_user,
    hash_password,
    require_global_role,
    revoke_sessions,
    set_session_cookies,
    verify_password,
)

router = APIRouter()
logger = logging.getLogger("fsr.auth")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LOCAL_ROLES = {"employee", "analyst", "reviewer", "team_lead"}
GLOBAL_ROLES = {"admin", "auditor", "employee", "analyst", "reviewer", "team_lead"}


def _audit_login_failure(db: DBSession, request: Request, email: str) -> None:
    audit_event(
        db,
        request,
        None,
        "auth.login",
        "user",
        email[:255],
        result="failed",
        actor_id=None,
        diff={"reason": "invalid_credentials"},
    )
    db.commit()


@router.post("/auth/login")
def login(request: Request, payload: dict = Body(default={}), db: DBSession = Depends(get_db)):
    if not get_settings().auth_local_enabled:
        raise ApiError(403, "LOCAL_LOGIN_DISABLED", "本地账号登录已关闭。")
    data = body_dict(payload)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not email or not password:
        raise validation_error("email" if not email else "password", "请输入邮箱和密码。", "required")
    ip = request.client.host if request.client else "unknown"
    rate_key = f"{ip}:{email}"
    check_login_rate(rate_key)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or user.status != "active" or not verify_password(str(password), user.password_hash):
        _audit_login_failure(db, request, email)
        raise ApiError(401, "INVALID_CREDENTIALS", "邮箱或密码错误。")
    clear_login_rate(rate_key)
    session, raw_token = create_session(db, user)
    audit_event(db, request, user, "auth.login", "user", user.id, result="ok", diff={"sessionId": session.id})
    db.commit()
    settings = get_settings()
    response = JSONResponse(wrap({"user": _user_payload(db, user), "csrfToken": session.csrf_token}, request))
    set_session_cookies(response, raw_token, session.csrf_token, settings.session_ttl_hours * 3600, db=db)
    return response


def _user_payload(db: DBSession, user: User) -> dict:
    from ..serializers import user_dict

    return user_dict(db, user)


@router.post("/auth/logout")
def logout(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    session = getattr(request.state, "session", None)
    if session is not None:
        session.revoked_at = utcnow()
        audit_event(db, request, user, "auth.logout", "session", session.id, result="ok", diff={})
        db.commit()
    response = JSONResponse(wrap({"loggedOut": True}, request))
    clear_session_cookies(response, db=db)
    return response


@router.get("/auth/providers")
def auth_providers(request: Request, db: DBSession = Depends(get_db)):
    settings = get_settings()
    oidc_configured = oidc_service.is_configured(settings)
    prefix = (settings.api_prefix or "/api/v1").rstrip("/")
    if not prefix.startswith("/"):
        prefix = "/" + prefix
    oidc_login_url = f"{prefix}/auth/oidc/start"
    admin_exists = db.scalar(select(User).where(User.email == (settings.admin_email or "admin@frontier.local").lower())) is not None
    providers = [
        {"id": "local", "label": "本地账号", "enabled": settings.auth_local_enabled, "type": "local"},
        {
            "id": "oidc",
            "label": "OIDC 单点登录",
            "enabled": oidc_configured,
            "type": "oidc",
            "status": "configured" if oidc_configured else "not_configured",
            "loginUrl": oidc_login_url,
            "startUrl": oidc_login_url,
        },
    ]
    return wrap({
            "local": bool(settings.auth_local_enabled),
            "oidc": oidc_configured,
            "oidcProvider": {
                "enabled": oidc_configured,
                "loginUrl": oidc_login_url,
                "startUrl": oidc_login_url,
            },
            "providers": providers,
            "initialized": admin_exists,
            "oidcMessage": None if oidc_configured else "OIDC 未配置，当前仅支持本地账号登录。",
    }, request)


@router.get("/auth/oidc/start")
def oidc_start(
    request: Request,
    return_to: Optional[str] = None,
    next: Optional[str] = None,
    db: DBSession = Depends(get_db),
):
    settings = get_settings()
    if not oidc_service.is_configured(settings):
        raise _oidc_not_configured_error(settings)
    redirect_uri = oidc_service.resolve_redirect_uri(str(request.base_url), settings)
    target = return_to if return_to is not None else next
    try:
        authorize_url, state_cookie = oidc_service.start_login(redirect_uri, target, settings)
    except OIDCError as exc:
        raise _oidc_api_error(exc)
    response = RedirectResponse(authorize_url, status_code=302)
    response.set_cookie(
        oidc_service.STATE_COOKIE,
        state_cookie,
        httponly=True,
        samesite="lax",
        secure=session_cookie_secure(db),
        max_age=oidc_service.STATE_TTL_SECONDS,
        path="/",
    )
    return response


def _oidc_not_configured_error(settings) -> ApiError:
    if settings.oidc_enabled:
        return ApiError(503, "OIDC_NOT_CONFIGURED", "OIDC 配置不完整，当前仅支持本地账号登录。")
    return ApiError(503, "OIDC_DISABLED", "OIDC 未配置，当前仅支持本地账号登录。")


def _oidc_api_error(exc: OIDCError) -> ApiError:
    return ApiError(exc.status_code, exc.code, exc.message, retryable=exc.retryable)


def _clear_oidc_state_cookie(response, db: DBSession) -> None:
    response.delete_cookie(
        oidc_service.STATE_COOKIE,
        path=oidc_service.STATE_COOKIE_PATH,
        secure=session_cookie_secure(db),
    )


def _oidc_failure_response(db: DBSession, request: Request, reason: str):
    try:
        db.rollback()
    except Exception:
        pass
    try:
        audit_event(
            db,
            request,
            None,
            "auth.login",
            "user",
            "oidc",
            result="failed",
            diff={"provider": "oidc", "reason": reason},
        )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("OIDC failed-login audit could not be recorded")
    response = RedirectResponse(url="/login?error=oidc_failed", status_code=302)
    _clear_oidc_state_cookie(response, db)
    return response


@router.get("/auth/oidc/callback")
def oidc_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: DBSession = Depends(get_db),
):
    settings = get_settings()
    if not oidc_service.is_configured(settings):
        raise _oidc_not_configured_error(settings)
    try:
        state_data = oidc_service.validate_state(
            request.cookies.get(oidc_service.STATE_COOKIE), state, settings, consume=True
        )
        if error:
            return _oidc_failure_response(db, request, "provider_error")
        if not code:
            return _oidc_failure_response(db, request, "missing_code")
        id_token = oidc_service.exchange_code(
            code, state_data["code_verifier"], state_data["redirect_uri"], settings
        )
        claims = oidc_service.validate_id_token(id_token, state_data["nonce"], settings)
        user, mapping = oidc_service.resolve_or_provision_user(db, claims, settings)
        if mapping in ("created", "bound"):
            audit_event(
                db,
                request,
                user,
                f"auth.oidc.{mapping}",
                "user",
                user.id,
                result="ok",
                diff={"provider": "oidc", "userId": user.id, "roles": list(user.roles or [])},
            )
        session, raw_token = create_session(db, user)
        audit_event(
            db,
            request,
            user,
            "auth.login",
            "user",
            user.id,
            result="ok",
            diff={"provider": "oidc", "userId": user.id, "sessionId": session.id},
        )
        db.commit()
        response = RedirectResponse(
            url=oidc_service.landing_path(user, state_data.get("return_to")),
            status_code=302,
        )
        set_session_cookies(
            response,
            raw_token,
            session.csrf_token,
            settings.session_ttl_hours * 3600,
            db=db,
        )
        _clear_oidc_state_cookie(response, db)
        return response
    except OIDCError as exc:
        return _oidc_failure_response(db, request, exc.code)
    except Exception as exc:
        # Never expose stack traces, tokens, upstream payloads or credentials in a redirect.
        logger.warning("OIDC callback failed: unexpected error type=%s", type(exc).__name__)
        return _oidc_failure_response(db, request, "unexpected_error")


@router.get("/scopes")
def list_scopes(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    visible = visible_scope_ids(db, user)
    scopes = db.scalars(select(Scope)).all()
    memberships = user_memberships(db, user.id)
    direct_roles: dict = {}
    for m in memberships:
        direct_roles.setdefault(m.scope_id, set()).add(m.role)
    items = []
    for scope in sorted([s for s in scopes if s.id in visible], key=lambda s: ({"company": 0, "team": 1, "project": 2, "personal": 3}.get(s.kind, 4), s.created_at)):
        roles = set(user.roles or []) | direct_roles.get(scope.id, set())
        items.append({
            "id": scope.id,
            "name": scope.name,
            "kind": scope.kind,
            "parentId": scope.parent_id,
            "ownerId": scope.owner_id,
            "description": scope.description,
            "roles": sorted(roles),
            "membershipRole": sorted(direct_roles.get(scope.id, set()))[0] if direct_roles.get(scope.id) else None,
            "canManage": "admin" in (user.roles or []) or has_scope_lead_role(db, user, scope.id),
            "canRead": True,
        })
    return wrap({"items": items, "scopes": items, "total": len(items)}, request)


def _scope_member_access(db: DBSession, user: User, scope: Scope) -> bool:
    if "admin" in (user.roles or []) or "auditor" in (user.roles or []):
        return True
    return scope.id in visible_scope_ids(db, user)


@router.get("/scopes/{scope_id}/members")
def list_scope_members(scope_id: str, request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    scope = found_or_404(db.get(Scope, scope_id))
    if not _scope_member_access(db, user, scope):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    from ..serializers import member_dict

    rows = db.scalars(select(Membership).where(Membership.scope_id == scope_id).order_by(Membership.created_at.asc())).all()
    items = [member_dict(db, row) for row in rows]
    return wrap({"items": items, "total": len(items), "scopeId": scope_id}, request)


@router.put("/scopes/{scope_id}/members/{user_id}")
def put_scope_member(
    scope_id: str,
    user_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    scope = found_or_404(db.get(Scope, scope_id))
    is_admin = "admin" in (user.roles or [])
    if not (is_admin or has_scope_lead_role(db, user, scope_id)):
        raise ApiError(403, "FORBIDDEN", "需要团队负责人或管理员权限。")
    role = str(data.get("role") or "").strip()
    if role == "admin":
        raise ApiError(403, "FORBIDDEN", "不能通过范围成员接口授予全局管理员权限。")
    if role not in LOCAL_ROLES:
        raise validation_error("role", "角色必须是 employee、analyst、reviewer 或 team_lead。", "invalid")
    target = found_or_404(db.get(User, user_id))
    if target.status != "active":
        raise ApiError(422, "USER_DISABLED", "不能为已停用用户设置范围角色。")
    # A team lead may not grant a role broader than their own administrative boundary.
    if not is_admin and scope.kind == "company":
        raise ApiError(403, "FORBIDDEN", "公司范围成员只能由管理员调整。")

    def handler():
        old_roles = [m.role for m in user_memberships(db, target.id) if m.scope_id == scope_id]
        links = db.scalars(select(Membership).where(Membership.user_id == target.id, Membership.scope_id == scope_id)).all()
        for link in links:
            db.delete(link)
        db.flush()
        new_member = Membership(user_id=target.id, scope_id=scope_id, role=role, is_responsible=False)
        db.add(new_member)
        target.policy_version = int(target.policy_version or 1) + 1
        db.flush()
        # A role change may remove review responsibilities: keep affected users informed.
        if role in ("reviewer", "team_lead") and "reviewer" not in old_roles and "team_lead" not in old_roles:
            notify_user(
                db,
                target.id,
                kind="todo",
                title=f"你已被设为「{scope.name}」的{role}",
                body="范围职责已更新，请查看待审内容。",
                dedupe_key=f"role:{scope_id}:{target.id}:v{target.policy_version}",
            )
        audit_event(
            db, request, user, "scope.member.update", "membership", new_member.id,
            scope_id=scope_id, diff={"userId": target.id, "scopeId": scope_id, "beforeRoles": old_roles, "afterRole": role},
        )
        db.commit()
        from ..serializers import member_dict

        return wrap(member_dict(db, new_member, target), request), 200

    return idempotent(db, user, request, f"scope.member.put:{scope_id}:{user_id}", data, handler)


@router.delete("/scopes/{scope_id}/members/{user_id}")
def remove_scope_member(
    scope_id: str,
    user_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    scope = found_or_404(db.get(Scope, scope_id))
    is_admin = "admin" in (user.roles or [])
    if not (is_admin or has_scope_lead_role(db, user, scope_id)):
        raise ApiError(403, "FORBIDDEN", "需要团队负责人或管理员权限。")
    if not is_admin and scope.kind == "company":
        raise ApiError(403, "FORBIDDEN", "公司范围成员只能由管理员调整。")
    target = found_or_404(db.get(User, user_id))

    def handler():
        links = db.scalars(select(Membership).where(Membership.user_id == target.id, Membership.scope_id == scope_id)).all()
        old_roles = [link.role for link in links]
        for link in links:
            db.delete(link)
        if links:
            target.policy_version = int(target.policy_version or 1) + 1
        db.flush()
        audit_event(
            db, request, user, "scope.member.remove", "membership", f"{scope_id}:{target.id}",
            scope_id=scope_id, diff={"userId": target.id, "scopeId": scope_id, "removedRoles": old_roles, "policyVersion": target.policy_version},
        )
        db.commit()
        return wrap({
            "scopeId": scope_id,
            "userId": target.id,
            "removed": len(old_roles),
            "policyVersion": target.policy_version,
        }, request), 200

    return idempotent(db, user, request, f"scope.member.remove:{scope_id}:{user_id}", {}, handler)


@router.post("/users")
def create_user(
    request: Request,
    payload: dict = Body(default={}),
    admin: User = Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    email = require_text(data, "email", "邮箱").lower()
    if not EMAIL_RE.match(email):
        raise validation_error("email", "邮箱格式无效。", "format")
    password = data.get("password")
    if not isinstance(password, str) or len(password) < 8:
        raise validation_error("password", "密码至少 8 位。", "too_short")
    display_name = optional_text(data, "displayName", "display_name", "name") or email.split("@")[0]
    roles_in = pick(data, "roles", "globalRoles", "global_roles") or []
    if not isinstance(roles_in, list):
        raise validation_error("roles", "roles 必须是数组。", "type_error")
    roles = []
    for r in roles_in:
        if r not in GLOBAL_ROLES:
            raise validation_error("roles", "全局角色无效，请使用 admin、auditor、employee、analyst、reviewer 或 team_lead。", "invalid")
        if r not in roles:
            roles.append(r)
    memberships_in = pick(data, "memberships") or []
    if not isinstance(memberships_in, list):
        raise validation_error("memberships", "memberships 必须是数组。", "type_error")
    if pick(data, "scopeId", "scope_id"):
        memberships_in = list(memberships_in) + [{"scopeId": pick(data, "scopeId", "scope_id"), "role": pick(data, "role") or "employee"}]
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise ApiError(409, "USER_EXISTS", "该邮箱已存在。")
    parsed_memberships = []
    for item in memberships_in:
        if not isinstance(item, dict):
            raise validation_error("memberships", "成员项必须是对象。", "type_error")
        sid = item.get("scopeId") or item.get("scope_id")
        role = item.get("role") or "employee"
        scope = db.get(Scope, sid) if sid else None
        if scope is None:
            raise validation_error("memberships", "范围不存在。", "invalid")
        if role == "admin":
            raise validation_error("memberships", "范围角色不能为全局 admin。", "invalid")
        if role not in LOCAL_ROLES:
            raise validation_error("memberships", "范围角色必须是 employee、analyst、reviewer 或 team_lead。", "invalid")
        parsed_memberships.append((sid, role))
    if "admin" in roles and not any(True for _ in parsed_memberships):
        company = db.get(Scope, "company")
        if company is not None:
            parsed_memberships.append((company.id, "employee"))
    new_user = User(
        email=email,
        display_name=display_name,
        password_hash=hash_password(password),
        status="active",
        roles=roles,
        policy_version=1,
    )
    db.add(new_user)
    db.flush()
    for sid, role in parsed_memberships:
        exists = db.scalar(select(Membership).where(Membership.user_id == new_user.id, Membership.scope_id == sid, Membership.role == role))
        if exists is None:
            db.add(Membership(user_id=new_user.id, scope_id=sid, role=role))
    audit_event(db, request, admin, "user.create", "user", new_user.id, result="ok", diff={"email": email, "roles": roles, "membershipCount": len(parsed_memberships)})
    db.commit()
    return JSONResponse(wrap(_user_payload(db, new_user), request), status_code=201)


@router.get("/users")
def list_users(
    request: Request,
    q: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
    admin: User = Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    limit_value = parse_int(limit, "limit", default=100, minimum=1, maximum=100) or 100
    rows = db.scalars(select(User).order_by(User.created_at.asc())).all()
    items = []
    needle = (q or "").strip().lower()
    for row in rows:
        if status and row.status != status:
            continue
        if needle and needle not in (row.email + " " + row.display_name).lower():
            continue
        items.append(_user_payload(db, row))
    return wrap({"items": items[:limit_value], "total": len(items)}, request)


@router.get("/directory/users")
def directory_users(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    rows = db.scalars(select(User).where(User.status == "active").order_by(User.display_name.asc())).all()
    items = [{"id": r.id, "displayName": r.display_name, "email": r.email, "globalRoles": list(r.roles or [])} for r in rows]
    return wrap({"items": items, "total": len(items)}, request)


@router.post("/users/{user_id}/disable")
def disable_user(
    user_id: str,
    request: Request,
    payload: dict = Body(default={}),
    admin: User = Depends(require_global_role("admin")),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    target = found_or_404(db.get(User, user_id))
    if target.status == "disabled":
        return wrap({**_user_payload(db, target), "alreadyDisabled": True, "cancelledJobs": 0, "reassignedTasks": 0}, request)
    if "admin" in (target.roles or []):
        active_admins = [
            u for u in db.scalars(select(User).where(User.status == "active")).all()
            if "admin" in (u.roles or []) and u.id != target.id
        ]
        if not active_admins:
            raise ApiError(409, "LAST_ADMIN", "不能停用最后一个有效管理员。")
    now = utcnow()
    try:
        target.status = "disabled"
        target.policy_version = int(target.policy_version or 1) + 1
        # Session revocation, job cancellation, task reassignment, delivery cancellation
        # and the audit row must commit or roll back as one unit.
        revoke_sessions(db, target.id)
        cancelled_jobs = 0
        stuck_jobs = db.scalars(select(Job).where(Job.status.in_(["queued", "running"]))).all()
        payload_keys = {"userId", "assigneeId", "ownerId", "recipientUserId", "createdBy", "created_by"}
        for job in stuck_jobs:
            job_payload = job.payload if isinstance(job.payload, dict) else {}
            references_user = job.created_by == target.id or any(job_payload.get(k) == target.id for k in payload_keys)
            if references_user:
                job.status = "cancelled"
                job.error = "用户已停用，排队/运行中的任务已取消。"
                job.lease_until = None
                cancelled_jobs += 1
        reassigned_tasks = 0
        tasks = db.scalars(select(Task).where(Task.assignee_id == target.id, Task.status.in_(["open", "in_progress", "blocked"]))).all()
        for task in tasks:
            before = {"assigneeId": task.assignee_id, "status": task.status}
            task.assignee_id = None
            task.version = int(task.version or 1) + 1
            db.add(TaskHistory(task_id=task.id, actor_id=admin.id, action="unassigned", before=before, after={"assigneeId": None, "status": task.status}, reason="用户停用，待办转交待分配"))
            notify_user(
                db,
                task.creator_id,
                kind="todo",
                title=f"待办待转交：{task.title}",
                body="原负责人账号已停用，任务已转为待分配，请重新指派。",
                task_id=task.id,
                event_id=task.event_id,
                dedupe_key=f"task:{task.id}:unassigned:v{task.version}",
                reason={"taskId": task.id, "reason": "assignee_disabled"},
            )
            reassigned_tasks += 1
        cancelled_deliveries = 0
        deliveries = db.scalars(
            select(Delivery).where(
                Delivery.recipient_user_id == target.id,
                Delivery.state.in_(["pending", "scheduled", "retry_wait", "sending"]),
            )
        ).all()
        for delivery in deliveries:
            delivery.state = "cancelled"
            delivery.last_error = "收件人已停用，待发消息已取消。"
            cancelled_deliveries += 1
        audit_event(
            db, request, admin, "user.disable", "user", target.id, result="ok",
            diff={"policyVersion": target.policy_version, "cancelledJobs": cancelled_jobs, "reassignedTasks": reassigned_tasks, "cancelledDeliveries": cancelled_deliveries},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    payload_out = _user_payload(db, target)
    payload_out.update({
        "alreadyDisabled": False,
        "cancelledJobs": cancelled_jobs,
        "reassignedTasks": reassigned_tasks,
        "cancelledDeliveries": cancelled_deliveries,
    })
    return wrap(payload_out, request)


@router.post("/directory/sync")
def directory_sync(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    settings = get_settings()
    if not (settings.directory_enabled or settings.oidc_enabled):
        raise ApiError(503, "DIRECTORY_NOT_CONFIGURED", "目录同步未配置。")
    raise ApiError(501, "DIRECTORY_NOT_IMPLEMENTED", "目录同步接口已配置，但尚未接入真实目录服务。")
