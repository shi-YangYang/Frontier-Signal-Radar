"""Shared account lifecycle operations.

Both the admin HTTP endpoint and directory synchronization disable accounts through
``disable_user_account`` so session revocation, job cancellation, task handoff,
delivery cancellation and audit stay in one transaction boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..common import audit_event
from ..db import utcnow
from ..domain import notify_user
from ..models import Delivery, Job, Task, TaskHistory, User
from ..security import revoke_sessions


class LastAdminError(Exception):
    """Raised when disabling or demoting the last active global admin."""


@dataclass
class DisableOutcome:
    already_disabled: bool
    policy_version: int
    sessions_revoked: int = 0
    cancelled_jobs: int = 0
    reassigned_tasks: int = 0
    cancelled_deliveries: int = 0


def has_other_active_admin(db: DBSession, target: User) -> bool:
    active_admins = [
        u
        for u in db.scalars(select(User).where(User.status == "active")).all()
        if "admin" in (u.roles or []) and u.id != target.id
    ]
    return bool(active_admins)


def disable_user_account(
    db: DBSession,
    target: User,
    actor: User,
    *,
    request: Optional[Request] = None,
    reason: str = "manual",
    notify_fn: Optional[Callable[..., Any]] = None,
) -> DisableOutcome:
    """Disable one account without committing; callers own the transaction."""
    if target.status == "disabled":
        return DisableOutcome(
            already_disabled=True,
            policy_version=int(target.policy_version or 1),
        )
    if "admin" in (target.roles or []) and not has_other_active_admin(db, target):
        raise LastAdminError("last active admin")

    notify = notify_fn or notify_user
    target.status = "disabled"
    target.policy_version = int(target.policy_version or 1) + 1
    sessions_revoked = revoke_sessions(db, target.id)

    cancelled_jobs = 0
    stuck_jobs = db.scalars(select(Job).where(Job.status.in_(["queued", "running"]))).all()
    payload_keys = {"userId", "assigneeId", "ownerId", "recipientUserId", "createdBy", "created_by"}
    for job in stuck_jobs:
        job_payload = job.payload if isinstance(job.payload, dict) else {}
        references_user = job.created_by == target.id or any(
            job_payload.get(k) == target.id for k in payload_keys
        )
        if references_user:
            job.status = "cancelled"
            job.error = "用户已停用，排队/运行中的任务已取消。"
            job.lease_until = None
            cancelled_jobs += 1

    reassigned_tasks = 0
    tasks = db.scalars(
        select(Task).where(
            Task.assignee_id == target.id,
            Task.status.in_(["open", "in_progress", "blocked"]),
        )
    ).all()
    for task in tasks:
        before = {"assigneeId": task.assignee_id, "status": task.status}
        task.assignee_id = None
        task.version = int(task.version or 1) + 1
        db.add(
            TaskHistory(
                task_id=task.id,
                actor_id=actor.id,
                action="unassigned",
                before=before,
                after={"assigneeId": None, "status": task.status},
                reason="用户停用，待办转交待分配",
            )
        )
        notify(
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
        db,
        request,
        actor,
        "user.disable",
        "user",
        target.id,
        result="ok",
        diff={
            "policyVersion": target.policy_version,
            "cancelledJobs": cancelled_jobs,
            "reassignedTasks": reassigned_tasks,
            "cancelledDeliveries": cancelled_deliveries,
            "reason": reason,
        },
    )
    db.flush()
    return DisableOutcome(
        already_disabled=False,
        policy_version=target.policy_version,
        sessions_revoked=sessions_revoked,
        cancelled_jobs=cancelled_jobs,
        reassigned_tasks=reassigned_tasks,
        cancelled_deliveries=cancelled_deliveries,
    )
