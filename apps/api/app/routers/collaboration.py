from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session as DBSession

from ..common import (
    audit_event,
    body_dict,
    found_or_404,
    idempotent,
    iso,
    optional_text,
    parse_bool,
    parse_dt,
    pick,
    require_text,
    validation_error,
    wrap,
)
from ..db import get_db, utcnow
from ..domain import (
    current_revision,
    has_review_role,
    has_scope_lead_role,
    notify_user,
    readable_event_by_id,
    reviewers_for_scope,
)
from ..models import (
    Comment,
    Event,
    Evidence,
    Report,
    ReportEdition,
    Scope,
    Task,
    TaskHistory,
    User,
)
from ..policy import can_action, can_read, readable_condition, scope_ancestors, user_memberships
from ..security import ApiError, get_current_user
from ..serializers import comment_dict, task_dict, task_history_dict

router = APIRouter()
MENTION_RE = re.compile(r"@([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
OBJECT_TYPES = {"event", "report", "task", "profile"}
TASK_STATUSES = {"open", "in_progress", "blocked", "done", "cancelled"}
LOCAL_ROLES = {"employee", "analyst", "reviewer", "team_lead"}
CLASS_RANK = {"internal": 0, "restricted": 1}


# ---------------------------------------------------------------------------
# Object resolution and comments
# ---------------------------------------------------------------------------


def _can_read_report_object(db: DBSession, user, report: Report) -> bool:
    edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
    if edition is not None and edition.status in ("published", "corrected", "withdrawn", "superseded") and edition.audience_scope_id:
        return can_read(db, user, scope_id=edition.audience_scope_id, classification=edition.audience_classification, object_type="report", object_id=report.id)
    return can_read(db, user, scope_id=report.scope_id, classification=report.classification, owner_id=report.owner_id, object_type="report", object_id=report.id)


def _resolve_object(db: DBSession, user, object_type: str, object_id: str) -> dict:
    if object_type == "event":
        event = readable_event_by_id(db, user, object_id)
        if event is None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        revision = current_revision(db, event)
        return {"obj": event, "type": "event", "id": event.id, "scopeId": event.scope_id, "classification": event.classification, "ownerId": event.owner_id, "eventId": event.id, "eventRevisionId": revision.id if revision else None}
    if object_type == "report":
        report = db.get(Report, object_id)
        if report is None or not _can_read_report_object(db, user, report):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        edition = db.get(ReportEdition, report.current_edition_id) if report.current_edition_id else None
        scope_id = report.scope_id
        if edition is not None and edition.audience_scope_id:
            scope_id = edition.audience_scope_id
        return {"obj": report, "type": "report", "id": report.id, "scopeId": scope_id, "classification": edition.audience_classification if edition else report.classification, "ownerId": report.owner_id, "eventId": None, "eventRevisionId": None}
    if object_type == "task":
        task = db.get(Task, object_id)
        if task is None or not can_read(db, user, scope_id=task.scope_id, classification=task.classification, owner_id=task.creator_id, object_type="task", object_id=task.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        return {"obj": task, "type": "task", "id": task.id, "scopeId": task.scope_id, "classification": task.classification, "ownerId": task.creator_id, "eventId": task.event_id, "eventRevisionId": task.event_revision_id}
    raise validation_error("objectType", "不支持的评论对象类型。", "invalid")


def _list_comment_rows(db: DBSession, user, obj: dict) -> List[dict]:
    rows = db.scalars(
        select(Comment).where(Comment.object_type == obj["type"], Comment.object_id == obj["id"]).order_by(Comment.created_at.asc(), Comment.id.asc())
    ).all()
    output = []
    for row in rows:
        if not can_read(db, user, scope_id=row.visibility_scope_id, classification=row.classification, owner_id=row.author_id, object_type="comment", object_id=row.id):
            continue
        data = comment_dict(db, row)
        data["canEdit"] = row.author_id == user.id and row.deleted_at is None
        output.append(data)
    return output


def list_comments(
    request: Request,
    objectType: Optional[str] = None,
    objectId: Optional[str] = None,
    eventId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    if eventId and not objectId:
        objectType, objectId = "event", eventId
    if not objectType or not objectId:
        raise validation_error("objectId", "请提供 objectType 与 objectId（或 eventId）。", "required")
    if objectType not in OBJECT_TYPES:
        raise validation_error("objectType", "不支持的评论对象类型。", "invalid")
    obj = _resolve_object(db, user, objectType, str(objectId))
    items = _list_comment_rows(db, user, obj)
    return wrap({"items": items, "total": len(items), "objectType": obj["type"], "objectId": obj["id"]}, request)


def _resolve_mentions(db: DBSession, mention_values: Any, body: str) -> List[User]:
    raw: List[Any] = []
    if mention_values is not None:
        if isinstance(mention_values, str):
            raw.append(mention_values)
        elif isinstance(mention_values, list):
            raw.extend(mention_values)
        else:
            raise validation_error("mentions", "mentions 必须是数组。", "type_error")
    raw.extend(MENTION_RE.findall(body or ""))
    resolved: Dict[str, User] = {}
    for item in raw:
        key = item.get("id") if isinstance(item, dict) else item
        if not isinstance(key, str) or not key.strip():
            continue
        key = key.strip().lstrip("@")
        user = db.get(User, key) if key.startswith("usr_") else None
        if user is None:
            user = db.scalar(select(User).where(User.email == key.lower()))
        if user is None:
            raise ApiError(422, "MENTION_UNKNOWN", "被提及的用户不存在。")
        resolved[user.id] = user
    return list(resolved.values())


def _check_mentions_can_read(db: DBSession, users: List[User], obj: dict, visibility_scope_id: str, classification: str) -> None:
    for mentioned in users:
        if mentioned.status != "active":
            raise ApiError(403, "MENTION_FORBIDDEN", "被提及用户账号不可用或无权查看该内容。")
        can_obj = can_read(
            db, mentioned, scope_id=obj["scopeId"], classification=obj["classification"], owner_id=obj.get("ownerId"),
            object_type=obj["type"], object_id=obj["id"],
        )
        can_comment = can_read(
            db, mentioned, scope_id=visibility_scope_id, classification=classification,
            owner_id=obj.get("ownerId"), object_type=obj["type"], object_id=obj["id"],
        )
        if not (can_obj and can_comment):
            raise ApiError(403, "MENTION_FORBIDDEN", "被提及用户无权查看该对象，未发送提及。")


def _notify_mentions(db: DBSession, comment: Comment, mentions: List[User], author, obj: dict) -> None:
    for mentioned in mentions:
        if mentioned.id == author.id:
            continue
        notify_user(
            db, mentioned.id, kind="mention",
            title=f"{author.display_name} 在评论中提到了你"[:500],
            body=comment.body[:300], event_id=obj.get("eventId"), event_revision_id=obj.get("eventRevisionId"),
            dedupe_key=f"mention:{comment.id}:{mentioned.id}",
            reason={"commentId": comment.id, "objectType": obj["type"], "objectId": obj["id"]},
        )


def create_comment(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    object_type = data.get("objectType") or data.get("object_type") or ("event" if data.get("eventId") or data.get("event_id") else None)
    object_id = pick(data, "objectId", "object_id", "eventId", "event_id")
    if not object_type or not object_id:
        raise validation_error("objectId", "请提供评论对象。", "required")
    if object_type not in OBJECT_TYPES:
        raise validation_error("objectType", "不支持的评论对象类型。", "invalid")
    obj = _resolve_object(db, user, str(object_type), str(object_id))
    body = require_text(data, "body", "评论内容", 4000)

    # Visibility can only become narrower than the object's scope, never broader.
    visibility_scope_id = pick(data, "visibilityScopeId", "visibility_scope_id") or obj["scopeId"]
    visibility = db.get(Scope, visibility_scope_id)
    if visibility is None:
        raise validation_error("visibilityScopeId", "可见范围不存在。", "invalid")
    ancestors = {s.id for s in scope_ancestors(db, visibility_scope_id)}
    if obj["scopeId"] not in ancestors:
        raise ApiError(403, "SCOPE_TOO_BROAD", "评论可见范围不能超过原对象的范围，也不能跨组扩大可见性。")
    requested_class = data.get("classification") or obj["classification"]
    if requested_class not in CLASS_RANK:
        raise validation_error("classification", "classification 必须是 internal 或 restricted。", "invalid")
    if CLASS_RANK[requested_class] < CLASS_RANK.get(obj["classification"], 1):
        raise ApiError(422, "CLASSIFICATION_TOO_BROAD", "评论密级不能低于原对象密级。")
    if not can_read(db, user, scope_id=visibility_scope_id, classification=requested_class, owner_id=user.id):
        raise ApiError(403, "FORBIDDEN", "无权以该可见范围发表评论。")
    parent_id = pick(data, "parentId", "parent_id")
    parent = None
    if parent_id:
        parent = db.get(Comment, str(parent_id))
        if parent is None or parent.object_type != obj["type"] or parent.object_id != obj["id"] or parent.deleted_at is not None:
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
        if not can_read(db, user, scope_id=parent.visibility_scope_id, classification=parent.classification, owner_id=parent.author_id, object_type="comment", object_id=parent.id):
            raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    mentioned_users = _resolve_mentions(db, data.get("mentions"), body)
    _check_mentions_can_read(db, mentioned_users, obj, visibility_scope_id, requested_class)

    def handler():
        comment = Comment(
            object_type=obj["type"], object_id=obj["id"], event_revision_id=obj.get("eventRevisionId"),
            parent_id=parent.id if parent else None, author_id=user.id, body=body,
            visibility_scope_id=visibility_scope_id, classification=requested_class,
            mentions=[u.id for u in mentioned_users],
        )
        db.add(comment)
        db.flush()
        _notify_mentions(db, comment, mentioned_users, user, obj)
        audit_event(db, request, user, "comment.create", "comment", comment.id, scope_id=visibility_scope_id, diff={"objectType": obj["type"], "objectId": obj["id"], "mentionCount": len(mentioned_users), "classification": requested_class})
        db.commit()
        data_out = comment_dict(db, comment)
        data_out["canEdit"] = True
        return wrap(data_out, request), 201

    return idempotent(db, user, request, "comment.create", data, handler)


def _comment_or_404(db: DBSession, user, comment_id: str) -> Comment:
    comment = found_or_404(db.get(Comment, comment_id))
    if not can_read(db, user, scope_id=comment.visibility_scope_id, classification=comment.classification, owner_id=comment.author_id, object_type="comment", object_id=comment.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return comment


def _can_moderate_comment(db: DBSession, user, comment: Comment) -> bool:
    return comment.author_id == user.id or has_review_role(
        db,
        user,
        comment.visibility_scope_id,
        classification=comment.classification,
        owner_id=comment.author_id,
        object_type="comment",
        object_id=comment.id,
    )


@router.get("/comments")
def get_comments(
    request: Request,
    objectType: Optional[str] = None,
    objectId: Optional[str] = None,
    eventId: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    return list_comments(request, objectType, objectId, eventId, user, db)


@router.post("/comments")
def post_comment(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    return create_comment(request, payload, user, db)


@router.get("/events/{event_id}/comments")
def event_comments(event_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    return list_comments(request, "event", event_id, None, user, db)


@router.post("/events/{event_id}/comments")
def post_event_comment(event_id: str, request: Request, payload: dict = Body(default={}), user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    data = dict(payload) if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        data.setdefault("objectType", "event")
        data.setdefault("objectId", event_id)
    return create_comment(request, data, user, db)


@router.patch("/comments/{comment_id}")
def patch_comment(
    comment_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    comment = _comment_or_404(db, user, comment_id)
    if comment.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "该评论已删除。")
    if not _can_moderate_comment(db, user, comment):
        raise ApiError(403, "FORBIDDEN", "只有作者或审核人可以编辑评论。")
    new_body = require_text(data, "body", "评论内容", 4000) if "body" in data else comment.body
    obj = _resolve_object(db, user, comment.object_type, comment.object_id)
    if "mentions" in data or "body" in data:
        mentioned_users = _resolve_mentions(db, data.get("mentions") if "mentions" in data else comment.mentions, new_body)
        _check_mentions_can_read(db, mentioned_users, obj, comment.visibility_scope_id, comment.classification)
    else:
        mentioned_users = []

    def handler():
        if "body" in data:
            comment.body = new_body
        if "mentions" in data or "body" in data:
            old_ids = set(comment.mentions or [])
            comment.mentions = [u.id for u in mentioned_users]
            _notify_mentions(db, comment, [u for u in mentioned_users if u.id not in old_ids], user, obj)
        comment.edited_at = utcnow()
        audit_event(db, request, user, "comment.update", "comment", comment.id, scope_id=comment.visibility_scope_id, diff={"edited": True, "mentionCount": len(comment.mentions or [])})
        db.commit()
        data_out = comment_dict(db, comment)
        data_out["canEdit"] = _can_moderate_comment(db, user, comment)
        return wrap(data_out, request), 200

    return idempotent(db, user, request, f"comment.update:{comment.id}", data, handler)


@router.delete("/comments/{comment_id}")
def delete_comment(comment_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    comment = _comment_or_404(db, user, comment_id)
    if not _can_moderate_comment(db, user, comment):
        raise ApiError(403, "FORBIDDEN", "只有作者或审核人可以删除评论。")
    if comment.deleted_at is None:
        comment.deleted_at = utcnow()
        audit_event(db, request, user, "comment.delete", "comment", comment.id, scope_id=comment.visibility_scope_id, diff={"softDeleted": True, "placeholder": True})
        db.commit()
    return wrap({**comment_dict(db, comment), "deleted": True, "placeholder": "该评论已删除"}, request)


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------


def _roles_for_scope(db: DBSession, user, scope_id: str) -> set:
    ancestors = {s.id for s in scope_ancestors(db, scope_id)}
    roles = set(user.roles or [])
    for membership in user_memberships(db, user.id):
        if membership.scope_id in ancestors:
            roles.add(membership.role)
    return roles


def _visible_task(db: DBSession, user, task_id: str) -> Task:
    task = found_or_404(db.get(Task, task_id))
    if not can_read(db, user, scope_id=task.scope_id, classification=task.classification, owner_id=task.creator_id, object_type="task", object_id=task.id):
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    return task


def _can_manage_task(db: DBSession, user, task: Task) -> bool:
    return task.creator_id == user.id or task.assignee_id == user.id or has_scope_lead_role(db, user, task.scope_id)


def _due_filter(task: Task, due: str, now: datetime) -> bool:
    if not due:
        return True
    if task.due_at is None:
        return due == "none"
    dt = task.due_at.replace(tzinfo=timezone.utc) if task.due_at.tzinfo is None else task.due_at.astimezone(timezone.utc)
    if due == "overdue":
        return dt < now and task.status not in ("done", "cancelled")
    if due == "today":
        return dt.date() == now.date()
    if due == "upcoming":
        return dt >= now
    if due == "none":
        return False
    raise validation_error("due", "due 必须是 overdue、today、upcoming 或 none。", "invalid")


@router.get("/tasks")
def list_tasks(
    request: Request,
    view: str = "all",
    status: Optional[str] = None,
    scopeId: Optional[str] = None,
    due: Optional[str] = None,
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    if view not in ("mine", "created", "team", "all"):
        raise validation_error("view", "view 必须是 mine、created、team 或 all。", "invalid")
    now = utcnow()
    rows = list(db.scalars(select(Task).where(readable_condition(Task, db, user))).all())
    if scopeId:
        rows = [t for t in rows if t.scope_id == scopeId]
    if status:
        statuses = {s.strip() for s in status.split(",") if s.strip()} if isinstance(status, str) else set(status)
        invalid = statuses - TASK_STATUSES
        if invalid:
            raise validation_error("status", "任务状态值无效。", "invalid")
        rows = [t for t in rows if t.status in statuses]
    if due:
        rows = [t for t in rows if _due_filter(t, due, now)]
    if view == "created":
        rows = [t for t in rows if t.creator_id == user.id]
    elif view == "mine":
        selected = []
        for t in rows:
            if t.assignee_id == user.id:
                selected.append(t)
            elif t.assignee_id is None and t.status == "open":
                if not t.assignee_role or t.assignee_role in _roles_for_scope(db, user, t.scope_id):
                    selected.append(t)
        rows = selected
    elif view == "team":
        from ..models import Scope

        kinds = {s.id: s.kind for s in db.scalars(select(Scope)).all()}
        rows = [t for t in rows if kinds.get(t.scope_id) != "personal"]
    order = {"open": 0, "in_progress": 1, "blocked": 2, "done": 3, "cancelled": 4}
    def sort_key(t: Task):
        due_ts = t.due_at.timestamp() if t.due_at else float("inf")
        return (order.get(t.status, 9), due_ts, -t.updated_at.timestamp() if t.updated_at else 0)
    rows.sort(key=sort_key)
    return wrap({"items": [task_dict(db, t) for t in rows], "total": len(rows)}, request)


@router.post("/tasks")
def create_task(
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    field_errors = []
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        field_errors.append({"field": "title", "message": "标题不能为空。", "code": "required"})
    event_id = pick(data, "eventId", "event_id")
    if not event_id:
        field_errors.append({"field": "eventId", "message": "必须关联可读事件。", "code": "required"})
    description = pick(data, "description", "completionCriteria", "completion_criteria")
    if not isinstance(description, str) or not description.strip():
        field_errors.append({"field": "description", "message": "必须填写完成标准。", "code": "required"})
    due_at_raw = pick(data, "dueAt", "due_at")
    if not due_at_raw:
        field_errors.append({"field": "dueAt", "message": "必须填写截止时间。", "code": "required"})
    assignee_id = pick(data, "assigneeId", "assignee_id")
    assignee_role = pick(data, "assigneeRole", "assignee_role")
    if not assignee_id and not assignee_role:
        field_errors.append({"field": "assigneeId", "message": "必须指定责任人或认领角色。", "code": "required"})
    if field_errors:
        raise ApiError(422, "VALIDATION_ERROR", "任务信息不完整。", field_errors)
    if assignee_role and assignee_role not in LOCAL_ROLES:
        raise validation_error("assigneeRole", "assigneeRole 无效。", "invalid")
    due_at = parse_dt(due_at_raw, "dueAt", required=True)
    event = readable_event_by_id(db, user, str(event_id))
    if event is None:
        raise ApiError(404, "NOT_FOUND", "内容不可用或无权访问。")
    scope_id = pick(data, "scopeId", "scope_id")
    if not scope_id:
        # Prefer the creator's own team/project scope that is allowed to read the event.
        candidates = []
        for membership in user_memberships(db, user.id):
            scope = db.get(Scope, membership.scope_id)
            if scope is None or scope.kind == "personal":
                continue
            if can_action(db, user, scope.id, "task:create") and can_read(db, user, scope_id=scope.id, classification="internal"):
                from ..domain import audience_can_read_object

                if audience_can_read_object(db, scope.id, "restricted", event.scope_id, event.classification):
                    candidates.append(scope)
        candidates.sort(key=lambda s: (0 if s.kind == "team" else 1, s.created_at))
        if candidates:
            scope_id = candidates[0].id
        else:
            scope_id = event.scope_id
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise validation_error("scopeId", "范围不存在。", "invalid")
    if not can_action(db, user, scope_id, "task:create"):
        raise ApiError(403, "FORBIDDEN", "没有在该范围创建任务的权限。")
    classification = data.get("classification") or event.classification
    if classification not in CLASS_RANK:
        raise validation_error("classification", "classification 无效。", "invalid")
    from ..domain import audience_can_read_object

    if not audience_can_read_object(db, scope_id, classification, event.scope_id, event.classification):
        raise ApiError(403, "SCOPE_TOO_BROAD", "任务范围/密级不能超过所关联事件的范围。")
    assignee = None
    if assignee_id:
        assignee = db.get(User, str(assignee_id))
        if assignee is None or assignee.status != "active":
            raise validation_error("assigneeId", "责任人不存在或已停用。", "invalid")
        if readable_event_by_id(db, assignee, event.id) is None:
            raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该事件，不能指派。")
        if not can_read(db, assignee, scope_id=scope_id, classification=classification):
            raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该任务范围，不能指派。")
        if not assignee_role:
            roles = _roles_for_scope(db, assignee, scope_id)
            assignee_role = next((r for r in ("team_lead", "reviewer", "analyst", "employee") if r in roles), None)
    revision = current_revision(db, event)

    def handler():
        task = Task(
            title=title.strip(), description=description.strip(), event_id=event.id,
            event_revision_id=revision.id if revision else None, scope_id=scope_id, classification=classification,
            creator_id=user.id, assignee_id=assignee.id if assignee else None, assignee_role=assignee_role,
            due_at=due_at, status="open", evidence_ids=[], version=1,
        )
        db.add(task)
        db.flush()
        db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="created", before={}, after={"title": task.title, "status": "open", "assigneeId": task.assignee_id, "assigneeRole": task.assignee_role, "dueAt": iso(task.due_at)}, reason=None))
        if assignee:
            db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="assigned", before={"assigneeId": None}, after={"assigneeId": assignee.id}, reason="创建时指派"))
            notify_user(
                db, assignee.id, kind="todo", title=f"新任务：{task.title}"[:500],
                body=(task.description or "请查看任务并给出结论与依据。")[:500], task_id=task.id, event_id=task.event_id,
                dedupe_key=f"task:{task.id}:assigned:v{task.version}", reason={"taskId": task.id, "assignedBy": user.id},
            )
        audit_event(db, request, user, "task.create", "task", task.id, scope_id=scope_id, diff={"eventId": event.id, "assigneeId": task.assignee_id, "assigneeRole": task.assignee_role, "status": "open"})
        db.commit()
        return wrap(task_dict(db, task, include_history=True), request), 201

    return idempotent(db, user, request, "task.create", data, handler)


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request, user=Depends(get_current_user), db: DBSession = Depends(get_db)):
    task = _visible_task(db, user, task_id)
    return wrap(task_dict(db, task, include_history=True), request)


def _conditional_task_update(db: DBSession, task: Task, base_version: int, values: dict) -> Task:
    result = db.execute(
        update(Task)
        .where(Task.id == task.id, Task.version == base_version, Task.status == task.status)
        .values(version=base_version + 1, updated_at=utcnow(), **values)
    )
    if result.rowcount != 1:
        db.rollback()
        current = db.get(Task, task.id)
        raise ApiError(409, "VERSION_CONFLICT", "任务已被其他人更新，请刷新后重试。", currentVersion=current.version if current else None)
    db.expire_all()
    return db.get(Task, task.id)


@router.patch("/tasks/{task_id}")
def patch_task(
    task_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    task = _visible_task(db, user, task_id)
    if not _can_manage_task(db, user, task):
        raise ApiError(403, "FORBIDDEN", "只有创建人、负责人或团队负责人可以更新任务。")
    expected = pick(data, "expectedVersion", "expected_version", "version")
    if expected is not None and int(expected) != int(task.version):
        raise ApiError(409, "VERSION_CONFLICT", "任务已被其他人更新，请刷新后重试。", currentVersion=task.version)
    values: dict = {}
    changed = []
    if "title" in data:
        values["title"] = require_text(data, "title", "标题", 500)
        changed.append("title")
    if "description" in data or "completionCriteria" in data:
        desc = pick(data, "description", "completionCriteria")
        if not isinstance(desc, str) or not desc.strip():
            raise validation_error("description", "完成标准不能为空。", "required")
        values["description"] = desc.strip()
        changed.append("description")
    if "dueAt" in data or "due_at" in data:
        values["due_at"] = parse_dt(pick(data, "dueAt", "due_at"), "dueAt", required=True)
        changed.append("dueAt")
    old_assignee = task.assignee_id
    new_assignee_id = old_assignee
    new_assignee_role = task.assignee_role
    if "assigneeRole" in data or "assignee_role" in data:
        role = pick(data, "assigneeRole", "assignee_role")
        if role is not None and role not in LOCAL_ROLES:
            raise validation_error("assigneeRole", "assigneeRole 无效。", "invalid")
        values["assignee_role"] = role
        new_assignee_role = role
        changed.append("assigneeRole")
    if "assigneeId" in data or "assignee_id" in data:
        raw_assignee = pick(data, "assigneeId", "assignee_id") if ("assigneeId" in data and data.get("assigneeId") is not None) or ("assignee_id" in data and data.get("assignee_id") is not None) else None
        if raw_assignee:
            assignee = db.get(User, str(raw_assignee))
            if assignee is None or assignee.status != "active":
                raise validation_error("assigneeId", "责任人不存在或已停用。", "invalid")
            if task.event_id:
                event = db.get(Event, task.event_id)
                if event is not None and readable_event_by_id(db, assignee, event.id) is None:
                    raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该事件，不能指派。")
            if not can_read(db, assignee, scope_id=task.scope_id, classification=task.classification):
                raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该任务范围，不能指派。")
            new_assignee_id = assignee.id
            values["assignee_id"] = assignee.id
        else:
            new_assignee_id = None
            values["assignee_id"] = None
        changed.append("assigneeId")
    if not values:
        raise validation_error("body", "没有可更新的字段。", "empty")

    def handler():
        updated = _conditional_task_update(db, task, task.version, values)
        actions = []
        if "assignee_id" in values and values["assignee_id"] != old_assignee:
            action = "transferred" if old_assignee else "assigned"
            actions.append(action)
            db.add(TaskHistory(task_id=task.id, actor_id=user.id, action=action, before={"assigneeId": old_assignee}, after={"assigneeId": new_assignee_id, "assigneeRole": new_assignee_role}, reason=optional_text(data, "reason", max_len=500)))
            if new_assignee_id:
                notify_user(
                    db, new_assignee_id, kind="todo", title=f"任务已转交给你：{updated.title}"[:500],
                    body="请查看任务详情并按要求处理。", task_id=task.id, event_id=task.event_id,
                    dedupe_key=f"task:{task.id}:assigned:v{updated.version}", reason={"taskId": task.id, "transferredBy": user.id},
                )
        if any(k in values for k in ("title", "description", "due_at", "assignee_role")):
            actions.append("updated")
            db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="updated", before={"version": task.version}, after={"version": updated.version, "fields": [k for k in values.keys() if k != "assignee_id"]}, reason=None))
        audit_event(db, request, user, "task.update", "task", task.id, scope_id=task.scope_id, diff={"fields": changed, "version": updated.version, "assigneeId": updated.assignee_id})
        db.commit()
        return wrap(task_dict(db, updated, include_history=True), request), 200

    return idempotent(db, user, request, f"task.update:{task.id}", data, handler)


@router.post("/tasks/{task_id}/transition")
def transition_task(
    task_id: str,
    request: Request,
    payload: dict = Body(default={}),
    user=Depends(get_current_user),
    db: DBSession = Depends(get_db),
):
    data = body_dict(payload)
    task = _visible_task(db, user, task_id)
    target = str(data.get("to") or data.get("status") or "").strip()
    if target not in TASK_STATUSES:
        raise validation_error("to", "目标状态无效。", "invalid")
    expected = pick(data, "expectedVersion", "expected_version")
    if expected is not None and int(expected) != int(task.version):
        raise ApiError(409, "VERSION_CONFLICT", "任务已被其他人更新，请刷新后重试。", currentVersion=task.version)
    if target == task.status:
        raise ApiError(409, "INVALID_TRANSITION", "任务已处于目标状态。", currentStatus=task.status)
    old_status = task.status
    base_version = task.version
    values: dict = {"status": target}
    history_action = "updated"
    history_before: dict = {"status": old_status, "version": base_version}
    history_after: dict = {"status": target, "version": base_version + 1}
    reason = optional_text(data, "reason", max_len=1000)
    notify_creator: Optional[tuple] = None
    notify_assignee: Optional[tuple] = None
    roles = _roles_for_scope(db, user, task.scope_id)
    is_manager = task.creator_id == user.id or has_scope_lead_role(db, user, task.scope_id)
    is_assignee = task.assignee_id == user.id

    def deny(msg: str = "无执行该状态变更的权限。"):
        raise ApiError(403, "FORBIDDEN", msg)

    if target == "in_progress":
        if old_status == "open":
            # Claim: an open task can be claimed by one eligible user; role-claim tasks accept
            # any member whose scope role matches, personal-assigned tasks only their assignee.
            if task.assignee_id is not None and task.assignee_id != user.id:
                raise ApiError(403, "FORBIDDEN", "任务已分派给其他成员，不能代他人认领。")
            if not can_action(db, user, task.scope_id, "task:claim") and not is_manager:
                raise ApiError(403, "FORBIDDEN", "没有认领该任务的权限。")
            if task.assignee_role and task.assignee_role not in roles and not is_manager:
                raise ApiError(403, "FORBIDDEN", "当前角色不符合该任务的认领组。")
            assignee_for_claim = user.id
            requested_assignee = pick(data, "assigneeId", "assignee_id")
            if requested_assignee and str(requested_assignee) != user.id:
                if not is_manager:
                    raise ApiError(403, "FORBIDDEN", "只有任务创建人或团队负责人可以指派他人。")
                target_user = db.get(User, str(requested_assignee))
                if target_user is None or target_user.status != "active":
                    raise validation_error("assigneeId", "责任人不存在或已停用。", "invalid")
                if task.event_id:
                    event = db.get(Event, task.event_id)
                    if event is not None and readable_event_by_id(db, target_user, event.id) is None:
                        raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该事件，不能指派。")
                if not can_read(db, target_user, scope_id=task.scope_id, classification=task.classification):
                    raise ApiError(422, "INVALID_ASSIGNEE", "责任人无权查看该任务范围，不能指派。")
                assignee_for_claim = target_user.id
            values.update({"assignee_id": assignee_for_claim, "blocked_reason": None})
            history_action = "claimed"
            history_before.update({"assigneeId": task.assignee_id})
            history_after.update({"assigneeId": assignee_for_claim})
            notify_creator = (
                f"任务已被认领：{task.title}", f"{user.display_name} 已认领任务。",
                f"task:{task.id}:claimed:v{base_version + 1}",
            )
            if assignee_for_claim != user.id:
                notify_assignee = (
                    f"新任务：{task.title}", "任务已分派给你，请查看并处理。",
                    f"task:{task.id}:assigned:v{base_version + 1}",
                )
        elif old_status == "blocked":
            if not (is_assignee or is_manager):
                deny("只有任务负责人、创建人或团队负责人可以恢复被阻塞任务。")
            values["blocked_reason"] = None
            history_action = "resumed"
        else:
            raise ApiError(409, "INVALID_TRANSITION", f"不能从 {old_status} 转为进行中。", currentStatus=old_status)
    elif target == "blocked":
        if old_status != "in_progress":
            raise ApiError(409, "INVALID_TRANSITION", "只有进行中的任务可以标记为阻塞。", currentStatus=old_status)
        if not (is_assignee or is_manager):
            deny("只有任务负责人、创建人或团队负责人可以标记阻塞。")
        blocked_reason = str(data.get("blockedReason") or data.get("blocked_reason") or "").strip()
        if not blocked_reason:
            raise ApiError(422, "VALIDATION_ERROR", "标记阻塞时必须填写阻塞原因。", [{"field": "blockedReason", "message": "阻塞原因不能为空。", "code": "required"}])
        values["blocked_reason"] = blocked_reason
        history_action = "blocked"
        history_after["blockedReason"] = blocked_reason
    elif target == "done":
        if old_status not in ("in_progress", "blocked"):
            raise ApiError(409, "INVALID_TRANSITION", "只有进行中或阻塞的任务可以完成。", currentStatus=old_status)
        if not (is_assignee or is_manager):
            deny("只有任务负责人、创建人或团队负责人可以完成任务。")
        conclusion = str(data.get("conclusion") or "").strip()
        evidence_ids = pick(data, "evidenceIds", "evidence_ids") or []
        outcome = str(data.get("outcome") or "").strip()
        errors = []
        if not conclusion:
            errors.append({"field": "conclusion", "message": "完成结论不能为空。", "code": "required"})
        if not isinstance(evidence_ids, list) or not evidence_ids:
            errors.append({"field": "evidenceIds", "message": "完成时必须提供至少一条可读依据。", "code": "required"})
        if outcome not in ("adopt", "observe", "irrelevant"):
            errors.append({"field": "outcome", "message": "outcome 必须是 adopt、observe 或 irrelevant。", "code": "invalid"})
        if errors:
            raise ApiError(422, "VALIDATION_ERROR", "完成任务的信息不完整。", errors)
        for eid in evidence_ids:
            ev = db.get(Evidence, str(eid))
            if ev is None or ev.status != "active" or not can_read(db, user, scope_id=ev.scope_id, classification=ev.classification, object_type="evidence", object_id=ev.id):
                raise ApiError(422, "EVIDENCE_NOT_READABLE", "完成依据不存在、已失效或当前身份不可读。", [{"field": "evidenceIds", "message": str(eid), "code": "invalid"}])
        values.update({"conclusion": conclusion, "evidence_ids": [str(e) for e in evidence_ids], "outcome": outcome, "blocked_reason": None})
        history_action = "done"
        history_after.update({"outcome": outcome, "evidenceIds": values["evidence_ids"], "conclusion": conclusion})
        notify_creator = (
            f"任务已完成：{task.title}", f"结论：{conclusion[:200]}", f"task:{task.id}:done:v{base_version + 1}",
        )
    elif target == "open":
        if old_status != "done":
            raise ApiError(409, "INVALID_TRANSITION", "只有已完成任务可以复开。", currentStatus=old_status)
        if not (is_assignee or is_manager):
            deny("只有任务负责人、创建人或团队负责人可以复开任务。")
        values["blocked_reason"] = None
        history_action = "reopened"
        history_before.update({"conclusionPreserved": bool(task.conclusion), "outcomePreserved": task.outcome, "evidenceIdsPreserved": list(task.evidence_ids or [])})
        history_after.update({"conclusionPreserved": True, "outcome": task.outcome, "evidenceIds": list(task.evidence_ids or [])})
        notify_assignee = (
            f"任务已复开：{task.title}", "任务被复开复核，原结论与依据已保留，请查看最新修订。", f"task:{task.id}:reopened:v{base_version + 1}",
        )
    elif target == "cancelled":
        if old_status not in ("open", "in_progress", "blocked"):
            raise ApiError(409, "INVALID_TRANSITION", "当前状态不能取消任务。", currentStatus=old_status)
        if not (is_manager or is_assignee):
            deny("只有任务负责人、创建人或团队负责人可以取消任务。")
        values["blocked_reason"] = None
        history_action = "cancelled"
        notify_assignee = (
            f"任务已取消：{task.title}", reason or "任务已取消。", f"task:{task.id}:cancelled:v{base_version + 1}",
        )

    def handler():
        updated = _conditional_task_update(db, task, base_version, values)
        db.add(TaskHistory(task_id=task.id, actor_id=user.id, action=history_action, before=history_before, after=history_after, reason=reason or values.get("blocked_reason")))
        if notify_creator and task.creator_id != user.id:
            notify_user(
                db, task.creator_id, kind="update", title=notify_creator[0][:500], body=notify_creator[1][:500],
                task_id=task.id, event_id=task.event_id, dedupe_key=notify_creator[2],
                reason={"taskId": task.id, "status": target, "conclusion": updated.conclusion} if target == "done" else {"taskId": task.id, "status": target},
            )
        target_assignee = updated.assignee_id or task.assignee_id
        if notify_assignee and target_assignee and target_assignee != user.id:
            notify_user(
                db, target_assignee, kind="todo" if target in ("open", "in_progress") else "update",
                title=notify_assignee[0][:500], body=notify_assignee[1][:500], task_id=task.id, event_id=task.event_id,
                dedupe_key=notify_assignee[2], reason={"taskId": task.id, "status": target, "actorId": user.id},
            )
        audit_event(
            db, request, user, "task.transition", "task", task.id, scope_id=task.scope_id,
            diff={"from": old_status, "to": target, "version": updated.version, "assigneeId": updated.assignee_id, "outcome": updated.outcome},
        )
        db.commit()
        return wrap(task_dict(db, updated, include_history=True), request), 200

    return idempotent(db, user, request, f"task.transition:{task.id}:{target}", data, handler)
