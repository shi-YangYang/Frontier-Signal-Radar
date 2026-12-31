from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.db import utcnow
from app.models import Comment, Event, InboxItem, Task, TaskHistory


def _add_product_event(session):
    event = Event(
        scope_id="team-product", classification="internal", subject="云舟", action="price_change", object="批处理套餐",
        title="仅产品团队可见的价格复核", headline="仅产品团队可见的价格复核", summary="用于评论可见范围测试。",
        verification="pending", status="active", score=50.0, score_components={}, scoring_version="v1",
        occurred_at=utcnow(), first_published_at=utcnow(), current_rev=1, change_type="price_change",
    )
    session.add(event)
    session.commit()
    return event.id


def test_comment_mentions_visibility_scopes_edit_and_soft_delete(employee, analyst, reviewer, eng, session):
    restricted_id = _add_product_event(session)
    # Mentioning a user who cannot read the object is rejected and writes no comment/mention inbox.
    before_comments = session.query(Comment).count()
    forbidden = employee.post("/api/v1/comments", json={"objectType": "event", "objectId": restricted_id, "body": "请 @eng@frontier.local 看一下", "mentions": ["usr_eng"]})
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "MENTION_FORBIDDEN"
    # Cross-group visibility cannot be broadened above the object's team scope.
    too_broad = employee.post("/api/v1/comments", json={"objectType": "event", "objectId": restricted_id, "body": "转发到全公司", "visibilityScopeId": "company"})
    assert too_broad.status_code == 403
    assert too_broad.json()["error"]["code"] == "SCOPE_TOO_BROAD"
    # A user outside the team cannot read the object at all.
    assert eng.get(f"/api/v1/events/{restricted_id}").status_code == 404
    assert eng.post("/api/v1/comments", json={"objectType": "event", "objectId": restricted_id, "body": "越权评论"}).status_code == 404
    session.expire_all()
    assert session.query(Comment).count() == before_comments

    comment = employee.post(f"/api/v1/events/{restricted_id}/comments", json={"body": "请审核，@reviewer@frontier.local"})
    assert comment.status_code == 201, comment.text
    cid = comment.json()["data"]["id"]
    assert "usr_reviewer" in comment.json()["data"]["mentions"]
    session.expire_all()
    mention_inbox = session.scalar(select(InboxItem).where(InboxItem.user_id == "usr_reviewer", InboxItem.kind == "mention"))
    assert mention_inbox is not None
    assert session.query(Comment).filter(Comment.object_id == restricted_id).count() == 1

    # Non-author non-reviewer cannot edit; reviewer can edit and leave editedAt; another author edits their own.
    assert analyst.patch(f"/api/v1/comments/{cid}", json={"body": "非作者修改"}).status_code == 403
    edited = reviewer.patch(f"/api/v1/comments/{cid}", json={"body": "审核人修订后的评论"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"]["body"] == "审核人修订后的评论"
    assert edited.json()["data"]["editedAt"] is not None
    deleted = reviewer.delete(f"/api/v1/comments/{cid}")
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted"] is True and deleted.json()["data"]["body"] == "该评论已删除"
    listed = employee.get(f"/api/v1/events/{restricted_id}/comments").json()["data"]["items"]
    placeholder = next(c for c in listed if c["id"] == cid)
    assert placeholder["deleted"] is True and placeholder["body"] == "该评论已删除"
    assert "审核人修订后的评论" not in str(listed)
    # A deleted comment cannot be edited back into life.
    assert employee.patch(f"/api/v1/comments/{cid}", json={"body": "复活"}).status_code == 404

    # Mentions on a company-wide event are allowed when the mentioned user can read it, and create inbox entries.
    ok_comment = employee.post("/api/v1/comments", json={"objectType": "event", "objectId": "evt-1", "body": "请分析员确认 @analyst@frontier.local", "mentions": ["usr_reviewer"]})
    assert ok_comment.status_code == 201, ok_comment.text
    assert set(ok_comment.json()["data"]["mentions"]) == {"usr_analyst", "usr_reviewer"}
    session.expire_all()
    assert session.scalar(select(InboxItem).where(InboxItem.user_id == "usr_analyst", InboxItem.kind == "mention", InboxItem.dedupe_key.like(f"mention:{ok_comment.json()['data']['id']}:%"))) is not None


def test_task_claim_conflict_validation_block_resume_and_reopen(employee, analyst, lead, session):
    # Claim open role task; only one claim succeeds even when two clients race with the same version.
    claim = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "in_progress", "expectedVersion": 1})
    assert claim.status_code == 200, claim.text
    asserted = claim.json()["data"]
    assert asserted["status"] == "in_progress" and asserted["assigneeId"] == "usr_employee" and asserted["version"] == 2
    conflict = analyst.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "in_progress", "expectedVersion": 1})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "VERSION_CONFLICT"
    assert conflict.json()["error"]["currentVersion"] == 2

    # Completion requirements are enforced.
    no_conclusion = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "done", "expectedVersion": 2, "conclusion": "  ", "evidenceIds": ["evd-1"], "outcome": "adopt"})
    assert no_conclusion.status_code == 422
    assert any(e["field"] == "conclusion" for e in no_conclusion.json()["error"]["fieldErrors"])
    no_evidence = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "done", "expectedVersion": 2, "conclusion": "已核对", "evidenceIds": [], "outcome": "adopt"})
    assert no_evidence.status_code == 422
    bad_outcome = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "done", "expectedVersion": 2, "conclusion": "已核对", "evidenceIds": ["evd-1"], "outcome": "unknown"})
    assert bad_outcome.status_code == 422
    restricted_evidence = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "done", "expectedVersion": 2, "conclusion": "已核对", "evidenceIds": ["evd-9"], "outcome": "adopt"})
    assert restricted_evidence.status_code == 422

    done = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "done", "expectedVersion": 2, "conclusion": "公告适用于中国大陆按量计费，但不推断总成本。", "evidenceIds": ["evd-1"], "outcome": "adopt"})
    assert done.status_code == 200, done.text
    done_data = done.json()["data"]
    assert done_data["status"] == "done" and done_data["outcome"] == "adopt" and done_data["version"] == 3
    assert done_data["conclusion"] and done_data["evidenceIds"] == ["evd-1"]
    actions = [h["action"] for h in done_data["history"]]
    assert "claimed" in actions and "done" in actions

    reopened = employee.post("/api/v1/tasks/tsk-demo-open/transition", json={"to": "open", "expectedVersion": 3})
    assert reopened.status_code == 200, reopened.text
    reopen_data = reopened.json()["data"]
    assert reopen_data["status"] == "open"
    assert reopen_data["conclusion"] == done_data["conclusion"]
    assert reopen_data["evidenceIds"] == ["evd-1"] and reopen_data["outcome"] == "adopt"
    assert any(h["action"] == "reopened" for h in reopen_data["history"])

    # Blocked requires a reason; resume clears it.
    claim2 = analyst.post("/api/v1/tasks/tsk-demo-assigned/transition", json={"to": "in_progress", "expectedVersion": 1})
    assert claim2.status_code == 200, claim2.text
    no_reason = analyst.post("/api/v1/tasks/tsk-demo-assigned/transition", json={"to": "blocked", "expectedVersion": 2})
    assert no_reason.status_code == 422
    assert no_reason.json()["error"]["fieldErrors"][0]["field"] == "blockedReason"
    blocked = analyst.post("/api/v1/tasks/tsk-demo-assigned/transition", json={"to": "blocked", "expectedVersion": 2, "blockedReason": "等待官方确认计费周期"})
    assert blocked.status_code == 200 and blocked.json()["data"]["status"] == "blocked" and blocked.json()["data"]["blockedReason"]
    resumed = analyst.post("/api/v1/tasks/tsk-demo-assigned/transition", json={"to": "in_progress", "expectedVersion": 3})
    assert resumed.status_code == 200 and resumed.json()["data"]["status"] == "in_progress" and resumed.json()["data"]["blockedReason"] is None

    # The wrong role cannot claim a task restricted to analyst.
    employee_try = employee.post("/api/v1/tasks/tsk-demo-assigned/transition", json={"to": "in_progress"})
    assert employee_try.status_code in (403, 409)

    # New task creation requires all minimum fields and a readable event.
    missing = lead.post("/api/v1/tasks", json={"title": "缺字段任务", "eventId": "evt-1"})
    assert missing.status_code == 422
    fields = {e["field"] for e in missing.json()["error"]["fieldErrors"]}
    assert {"description", "dueAt", "assigneeId"}.issubset(fields)
    restricted = lead.post("/api/v1/tasks", json={"title": "受限事件任务", "eventId": "evt-5", "description": "标准", "dueAt": (utcnow() + timedelta(days=1)).isoformat(), "assigneeId": "usr_employee"})
    assert restricted.status_code == 404
    created = lead.post("/api/v1/tasks", json={"title": "核对批处理影响", "eventId": "evt-1", "description": "给出采用/观察/无关结论及依据。", "dueAt": (utcnow() + timedelta(days=2)).isoformat(), "assigneeId": "usr_employee", "scopeId": "team-product"})
    assert created.status_code == 201, created.text
    task = created.json()["data"]
    assert task["status"] == "open" and task["assigneeId"] == "usr_employee" and task["version"] == 1
    assert any(h["action"] == "created" for h in task["history"])
    assert any(h["action"] == "assigned" for h in task["history"])
    task_id = task["id"]

    # Optimistic update + transfer.
    updated = lead.patch(f"/api/v1/tasks/{task_id}", json={"assigneeId": "usr_analyst", "title": "核对批处理影响（转交）", "expectedVersion": 1})
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["assigneeId"] == "usr_analyst" and updated.json()["data"]["version"] == 2
    assert any(h["action"] == "transferred" for h in updated.json()["data"]["history"])
    stale = lead.patch(f"/api/v1/tasks/{task_id}", json={"title": "过期写", "expectedVersion": 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    session.expire_all()
    assert session.get(Task, task_id).assignee_id == "usr_analyst"
    assert session.query(InboxItem).filter(InboxItem.user_id == "usr_analyst", InboxItem.task_id == task_id).count() >= 1

    # Mine / created / status filters are permission-aware.
    mine = analyst.get("/api/v1/tasks", params={"view": "mine"}).json()["data"]["items"]
    assert any(t["id"] == "tsk-demo-assigned" for t in mine)
    created_view = analyst.get("/api/v1/tasks", params={"view": "created"}).json()["data"]["items"]
    assert all(t["creatorId"] == "usr_analyst" for t in created_view)
    invalid_status = analyst.get("/api/v1/tasks", params={"status": "bogus"})
    assert invalid_status.status_code == 422
