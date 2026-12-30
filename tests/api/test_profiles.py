from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.db import utcnow
from app.models import Profile, ProfileRevision


def _future(days=10):
    return (utcnow() + timedelta(days=days)).isoformat()


def test_profile_workflow_revision_review_expiry_and_impact_generation(analyst, reviewer, session):
    created = analyst.post("/api/v1/profiles", json={
        "name": "批处理成本画像", "scopeId": "team-product", "focus": "评估推理单价对批处理任务的影响",
        "dependencies": {"products": ["云舟", "批处理"], "workloads": ["批处理"]}, "region": "中国大陆",
        "expiry": _future(15), "restrictions": {"externalModelAllowed": False},
    })
    assert created.status_code == 201, created.text
    profile = created.json()["data"]
    pid = profile["id"]
    assert profile["status"] == "draft" and profile["currentRevision"] == 1
    assert profile["activeRevision"]["status"] == "draft"
    assert profile["activeRevision"]["reviewedBy"] is None

    # Employee is not creator and has no reviewer role; only reviewer/team_lead can review.
    approve = reviewer.post(f"/api/v1/profiles/{pid}/revisions/1/review", json={"decision": "approve", "reason": "范围与依赖已核对"})
    assert approve.status_code == 200, approve.text
    approved = approve.json()["data"]
    assert approved["status"] == "active" and approved["currentRevision"] == 1
    assert approved["activeRevision"]["reviewedBy"] == "usr_reviewer"
    assert approved["activeRevision"]["status"] == "active"

    # New revision starts as draft while the active revision stays in force.
    rev2 = analyst.post(f"/api/v1/profiles/{pid}/revisions", json={"focus": "加入按量计费限制", "dependencies": {"products": ["云舟", "批处理"], "workloads": ["批处理", "在线推理"]}, "expiry": _future(20)})
    assert rev2.status_code == 201, rev2.text
    draft_profile = rev2.json()["data"]
    assert draft_profile["status"] == "active" and draft_profile["currentRevision"] == 1
    rev2_info = next(r for r in draft_profile["revisions"] if r["rev"] == 2)
    assert rev2_info["status"] == "draft"
    # The reviewer can approve revision 2; revision 1 is retained as superseded history.
    approve2 = reviewer.post(f"/api/v1/profiles/{pid}/revisions/2/review", json={"decision": "approve", "reason": "修订口径清晰"})
    assert approve2.status_code == 200, approve2.text
    approved2 = approve2.json()["data"]
    assert approved2["currentRevision"] == 2 and approved2["activeRevision"]["rev"] == 2
    revs = {r["rev"]: r for r in approved2["revisions"]}
    assert revs[1]["status"] == "superseded" and revs[2]["status"] == "active"

    # Re-deciding a decided revision is rejected.
    again = reviewer.post(f"/api/v1/profiles/{pid}/revisions/2/review", json={"decision": "reject", "reason": "重复"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "REVISION_ALREADY_DECIDED"

    # Rejecting a new revision requires a reason and leaves the active revision untouched.
    rev3 = analyst.post(f"/api/v1/profiles/{pid}/revisions", json={"focus": "不完整修订"}).json()["data"]
    assert rev3["currentRevision"] == 2
    no_reason = reviewer.post(f"/api/v1/profiles/{pid}/revisions/3/review", json={"decision": "reject"})
    assert no_reason.status_code == 422
    reject = reviewer.post(f"/api/v1/profiles/{pid}/revisions/3/review", json={"decision": "reject", "reason": "依赖缺少批处理负载"})
    assert reject.status_code == 200, reject.text
    reject_data = reject.json()["data"]
    assert reject_data["status"] == "active" and reject_data["currentRevision"] == 2
    assert next(r for r in reject_data["revisions"] if r["rev"] == 3)["status"] == "rejected"

    # Generating an impact uses rules offline and stores it only in the profile scope; repeat calls reuse it.
    generated = analyst.post("/api/v1/events/evt-2/impacts/generate", json={"profileId": pid})
    assert generated.status_code == 201, generated.text
    impact = generated.json()["data"]
    assert impact["scopeId"] == "team-product" and impact["generatedBy"] == "rules" and impact["model"] == "offline-rules"
    assert impact["profileRevisionId"] == approved2["currentRevisionId"]
    assert impact["hypothesis"] and impact["condition"] and impact["check"]
    assert "evd-4" in impact["evidenceIds"] and "evd-5" in impact["evidenceIds"]
    reused = analyst.post("/api/v1/events/evt-2/impacts/generate", json={"profileId": pid})
    assert reused.status_code == 200 and reused.json()["data"]["id"] == impact["id"] and reused.json()["data"]["reused"] is True
    # Event summary is not overwritten by the team-scoped impact.
    assert "基于画像" not in analyst.get("/api/v1/events/evt-2").json()["data"]["event"]["summary"]

    # Expired draft cannot be approved.
    expired_profile = analyst.post("/api/v1/profiles", json={
        "name": "已过期画像草稿", "scopeId": "team-product", "focus": "过期校验",
        "dependencies": {"products": ["云舟"]}, "expiry": (utcnow() - timedelta(days=1)).isoformat(),
    })
    assert expired_profile.status_code == 201
    expired_id = expired_profile.json()["data"]["id"]
    expired_approve = reviewer.post(f"/api/v1/profiles/{expired_id}/revisions/1/review", json={"decision": "approve", "reason": "尝试生效"})
    assert expired_approve.status_code == 409 and expired_approve.json()["error"]["code"] == "PROFILE_EXPIRED"

    # Once the active profile expires, new impacts are blocked; existing impacts remain visible with an expired marker.
    current_rev = session.scalar(select(ProfileRevision).where(ProfileRevision.profile_id == pid, ProfileRevision.rev == 2))
    current_rev.expiry = utcnow() - timedelta(hours=1)
    session.commit()
    blocked = analyst.post("/api/v1/events/evt-3/impacts/generate", json={"profileId": pid})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "PROFILE_EXPIRED"
    impacts = analyst.get("/api/v1/events/evt-2/impacts").json()["data"]
    assert impacts["total"] >= 1
    stored = next(i for i in impacts["items"] if i["id"] == impact["id"])
    assert stored["profileExpired"] is True
    listing = analyst.get("/api/v1/profiles").json()["data"]["items"]
    listed = next(p for p in listing if p["id"] == pid)
    assert listed["expired"] is True and listed["status"] == "expired"


def test_restricted_profile_and_impacts_are_hidden_from_unauthorized_users(employee, admin, eng, analyst, session):
    profile = Profile(id="profile-secret", scope_id="project-eng-secret", classification="restricted", name="芯片受限画像", status="active", owner_id="usr_eng", current_revision=1, current_revision_id="prf-secret-1")
    session.add(profile)
    session.flush()
    session.add(ProfileRevision(id="prf-secret-1", profile_id="profile-secret", rev=1, focus="受限流片依赖", dependencies={"products": ["芯片"]}, expiry=utcnow() + timedelta(days=10), restrictions={}, status="active", created_by="usr_eng", reviewed_by="usr_eng"))
    session.commit()

    assert eng.get("/api/v1/profiles/profile-secret").status_code == 200
    for client in (employee, analyst, admin):
        assert client.get("/api/v1/profiles/profile-secret").status_code == 404
        assert all(p["id"] != "profile-secret" for p in client.get("/api/v1/profiles").json()["data"]["items"])
        assert client.post("/api/v1/events/evt-5/impacts/generate", json={"profileId": "profile-secret"}).status_code == 404
        assert client.get("/api/v1/events/evt-5/impacts").status_code == 404
    assert eng.get("/api/v1/events/evt-5/impacts").status_code == 200
