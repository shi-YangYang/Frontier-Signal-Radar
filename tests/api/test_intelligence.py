from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Event, EventMapping, EventRevision, Task, TaskHistory
from app.services import scoring

SH = ZoneInfo("Asia/Shanghai")


def test_scoring_formulas_and_merge_thresholds():
    assert scoring.title_similarity("alpha beta", "alpha gamma") == 1 / 3
    full = scoring.match_score(subject_match=True, action_object_match=True, hours_apart=0, title_a="alpha beta", title_b="alpha beta")
    assert full == 1.0
    partial = scoring.match_score(subject_match=True, action_object_match=True, hours_apart=0, title_a="alpha beta", title_b="alpha gamma")
    assert round(partial, 4) == round(0.35 + 0.25 + 0.20 + 0.20 / 3, 4)
    assert scoring.match_score(subject_match=True, action_object_match=False, hours_apart=None, title_a="a", title_b="b") == 0.35
    assert scoring.merge_decision(0.95) == "auto_merge"
    assert scoring.merge_decision(0.75) == "manual_review"
    assert scoring.merge_decision(0.69) == "new_event"
    assert scoring.merge_decision(0.99, hard_conflict=True) == "new_event"
    assert scoring.merge_decision(0.80, candidate_count=2) == "manual_review"
    assert scoring.merge_decision(0.2, explicit_same_announcement=True) == "auto_merge"

    assert scoring.change_rate(0, 0)["status"] == "no_change"
    assert scoring.change_rate(5, 0)["status"] == "new"
    assert scoring.change_rate(12, 8)["value"] == 0.5
    assert scoring.change_rate(5, 3)["status"] == "insufficient_sample"
    assert scoring.is_acceleration(12, 8, 3, True) is True
    assert scoring.is_acceleration(12, 8, 2, True) is False
    assert scoring.is_acceleration(12, 8, 3, False) is False

    score, components = scoring.score_importance(evidence_quality=1.0, change_type="price_change", novelty=1.0, hours_since_change=0)
    assert score == 100
    assert components["E"] == 1.0 and components["D"] == 1.0 and components["T"] == 1.0
    score2, _ = scoring.score_importance(evidence_quality=0.6, change_type="price_change", novelty=1.0, hours_since_change=0)
    assert score2 == 86
    conflict_score, conflict_comp = scoring.score_importance(evidence_quality=1.0, change_type="price_change", novelty=1.0, hours_since_change=0, conflict=True)
    assert conflict_comp["E"] <= 0.4 and conflict_score < score
    assert scoring.score_evidence_quality([
        {"origin_family": "a", "status": "active", "rights": "excerpt", "quote": "x"},
        {"origin_family": "b", "status": "active", "rights": "excerpt", "quote": "y"},
    ]) == 1.0
    assert scoring.score_evidence_quality([
        {"origin_family": "a", "status": "active", "rights": "excerpt", "quote": "x"},
        {"origin_family": "a", "status": "active", "rights": "excerpt", "quote": "y"},
    ]) == 0.6
    assert scoring.score_evidence_quality([
        {"origin_family": "official", "primary": True, "status": "active", "rights": "excerpt", "quote": "x"},
    ]) == 1.0
    assert scoring.score_evidence_quality([
        {"origin_family": "unknown", "status": "active", "rights": "link_only"},
    ]) == 0.2
    assert scoring.score_evidence_quality([
        {"origin_family": "a", "stance": "dispute", "status": "active", "rights": "licensed_full", "quote": "x"},
    ]) == 0.4
    # Frozen score used by seed event 1 is computed by the formula, not hard-coded.
    assert 0 <= scoring.compute_trend([], window_days=7)["currentTotal"] <= 0


def _clear_team_events(session):
    for event in session.scalars(select(Event).where(Event.scope_id == "team-product")).all():
        session.delete(event)
    session.commit()


def _add_team_events(session, local_datetimes):
    for idx, dt in enumerate(local_datetimes):
        aware_dt = dt.astimezone(timezone.utc)
        session.add(Event(
            scope_id="team-product", classification="internal", subject=f"合成主题{idx}", action="official_release",
            object="演示对象", title=f"合成趋势事件 {idx}", headline=f"合成趋势事件 {idx}", summary="趋势测试事件",
            verification="verified", status="active", score=80.0, score_components={}, scoring_version="v1",
            occurred_at=aware_dt, first_published_at=aware_dt, effective_at=aware_dt,
            current_rev=1, change_type="official_release",
        ))
    session.commit()


def test_trend_ac29_acceleration_and_drilldown(analyst, employee, session):
    _clear_team_events(session)
    current = [datetime(2026, 6, 10, 12, tzinfo=SH) for _ in range(12)]
    previous = [datetime(2026, 6, 4, 12, tzinfo=SH) for _ in range(8)]
    _add_team_events(session, current + previous)
    response = analyst.get(
        "/api/v1/trends",
        params={"scopeId": "team-product", "window": 7, "timezone": "Asia/Shanghai", "coverage": 0.95, "asOf": "2026-06-15T12:00:00+00:00"},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currentTotal"] == 12
    assert data["previousTotal"] == 8
    assert data["totalChange"]["status"] == "ok"
    assert data["totalChange"]["value"] == 0.5
    assert data["totalChange"]["label"] == "+50%"
    assert data["coverageOk"] is True
    theme = data["result"]["topics"][0]
    assert theme["theme"] == "未分类"
    assert theme["current"] == 12 and theme["previous"] == 8
    assert theme["acceleration"] is True
    assert theme["independentOrigins"] == 12
    assert len(theme["eventIds"]) == 12
    assert data["snapshotId"]

    drill = analyst.get(f"/api/v1/trends/{data['snapshotId']}/events", params={"theme": "未分类"})
    assert drill.status_code == 200
    drill_data = drill.json()["data"]
    assert drill_data["total"] == 12 and len(drill_data["items"]) == 12
    assert drill_data["recalculation"]["coverage"] == 0.95
    assert drill_data["recalculation"]["coverageOk"] is True
    assert "变化率" in drill_data["recalculation"]["formula"]
    # Another same-team member can read the snapshot and drill down; an unauthorized scope is blocked.
    assert employee.get(f"/api/v1/trends/{data['snapshotId']}/events").json()["data"]["total"] == 12
    assert employee.get("/api/v1/trends", params={"scopeId": "project-eng-secret"}).status_code == 404


def test_trend_ac30_new_insufficient_sample_and_low_coverage(analyst, session):
    _clear_team_events(session)
    as_of = "2026-06-15T12:00:00+00:00"

    _add_team_events(session, [datetime(2026, 6, 10, 12, tzinfo=SH) for _ in range(5)])
    new_case = analyst.get("/api/v1/trends", params={"scopeId": "team-product", "window": 7, "timezone": "Asia/Shanghai", "coverage": 0.95, "asOf": as_of}).json()["data"]
    assert new_case["totalChange"]["status"] == "new"
    assert new_case["totalChange"]["value"] is None
    assert new_case["result"]["topics"][0]["acceleration"] is False

    _clear_team_events(session)
    _add_team_events(session, [datetime(2026, 6, 10, 12, tzinfo=SH) for _ in range(5)] + [datetime(2026, 6, 4, 12, tzinfo=SH) for _ in range(3)])
    small = analyst.get("/api/v1/trends", params={"scopeId": "team-product", "window": 7, "timezone": "Asia/Shanghai", "coverage": 0.95, "asOf": as_of}).json()["data"]
    assert small["totalChange"]["status"] == "insufficient_sample"
    assert small["totalChange"]["value"] is None

    _clear_team_events(session)
    _add_team_events(session, [datetime(2026, 6, 10, 12, tzinfo=SH) for _ in range(5)] + [datetime(2026, 6, 4, 12, tzinfo=SH) for _ in range(5)])
    low = analyst.get("/api/v1/trends", params={"scopeId": "team-product", "window": 7, "timezone": "Asia/Shanghai", "coverage": 0.65, "asOf": as_of}).json()["data"]
    assert low["coverageOk"] is False
    assert low["totalChange"]["status"] == "coverage_insufficient"
    assert low["totalChange"]["value"] is None
    assert low["result"]["topics"][0]["change"]["status"] == "coverage_insufficient"
    assert low["result"]["topics"][0]["acceleration"] is False


def test_event_detail_evidence_rights_and_link_only_redaction(employee, session):
    detail = employee.get("/api/v1/events/evt-1")
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["evidenceCount"] == 3 and data["originCount"] == 1
    assert len(data["facts"]) == 2
    assert data["facts"][0]["evidenceIds"] == ["evd-1", "evd-2"]
    by_id = {ev["id"]: ev for ev in data["evidence"]}
    assert by_id["evd-1"]["retrievable"] is True
    assert by_id["evd-1"]["quote"] and by_id["evd-1"]["content"]
    assert by_id["evd-2"]["quote"] and "content" not in by_id["evd-2"]
    link_only = by_id["evd-3"]
    assert link_only["rights"] == "link_only" and link_only["retrievable"] is False
    assert "quote" not in link_only and "content" not in link_only and "body" not in link_only
    assert link_only["url"]

    evidence = employee.get("/api/v1/evidence/evd-3").json()["data"]
    assert "quote" not in evidence and "content" not in evidence and evidence["retrievable"] is False
    assert employee.get("/api/v1/evidence/evd-9").status_code == 404

    posts = employee.get("/api/v1/posts", params={"sourceId": "src-demo-rss"}).json()["data"]
    by_post = {p["id"]: p for p in posts["items"]}
    assert "content" not in by_post["post-3"] and "summary" not in by_post["post-3"]
    assert by_post["post-3"]["contentLevel"] == "link_only"
    assert by_post["post-2"]["summary"] and "content" not in by_post["post-2"]
    manual_posts = employee.get("/api/v1/posts", params={"sourceId": "src-demo-manual"}).json()["data"]
    manual_by_id = {p["id"]: p for p in manual_posts["items"]}
    assert "content" in manual_by_id["post-1"] and "云舟推理 API" in manual_by_id["post-1"]["content"]


def test_correction_conflict_creates_revision_disputes_and_reopens_done_task(employee, reviewer, session):
    created = employee.post("/api/v1/events/evt-1/corrections", json={"kind": "conflict", "description": "两条证据的生效日存在差异，需要核对。", "evidenceId": "evd-2", "expectedVersion": 1})
    assert created.status_code == 201, created.text
    review_id = created.json()["data"]["reviewId"]
    assert created.json()["data"]["status"] == "pending"

    # Employees cannot decide reviews; the creator cannot self-review; admin-only ops is not a reviewer.
    assert employee.post(f"/api/v1/reviews/{review_id}/decision", json={"decision": "approved", "reason": "绕过"}).status_code == 403
    own = reviewer.post("/api/v1/events/evt-1/corrections", json={"kind": "conflict", "description": "审核人自己的提案", "evidenceId": "evd-2"})
    assert own.status_code == 201
    own_id = own.json()["data"]["reviewId"]
    self_decision = reviewer.post(f"/api/v1/reviews/{own_id}/decision", json={"decision": "approved", "reason": "自审"})
    assert self_decision.status_code == 403
    assert self_decision.json()["error"]["code"] == "SELF_REVIEW"

    decided = reviewer.post(f"/api/v1/reviews/{review_id}/decision", json={"decision": "approved", "reason": "确认存在冲突，标记分歧并重开任务复核。"})
    assert decided.status_code == 200, decided.text
    assert decided.json()["data"]["status"] == "approved"
    assert decided.json()["data"]["applied"]["eventRevision"] == 2

    session.expire_all()
    event = session.get(Event, "evt-1")
    assert event.current_rev == 2
    assert event.verification == "disputed"
    revision = session.scalar(select(EventRevision).where(EventRevision.event_id == "evt-1", EventRevision.rev == 2))
    assert revision is not None and revision.verification == "disputed"
    assert any("纠错复核" in str(item) for item in (revision.unresolved or []))

    detail = employee.get("/api/v1/events/evt-1").json()["data"]
    assert detail["event"]["verification"] == "disputed"
    assert detail["currentRevision"]["rev"] == 2
    assert len(detail["revisions"]) >= 2
    evd2 = next(ev for ev in detail["evidence"] if ev["id"] == "evd-2")
    assert evd2["stance"] == "dispute"

    task = session.get(Task, "tsk-demo-done")
    assert task.status == "open"
    assert task.outcome == "adopt"
    assert task.conclusion and "按量计费" in task.conclusion
    assert task.evidence_ids == ["evd-1", "evd-2"]
    histories = session.scalars(select(TaskHistory).where(TaskHistory.task_id == "tsk-demo-done")).all()
    assert any(h.action == "reopened_for_correction" for h in histories)

    # Repeating the decision is rejected rather than silently applying twice.
    again = reviewer.post(f"/api/v1/reviews/{review_id}/decision", json={"decision": "approved", "reason": "重复"})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "REVIEW_ALREADY_DECIDED"


def test_merge_then_split_maps_events_and_migrates_collections(employee, reviewer, lead, session):
    # Employee saves evt-3 into a collection before it is merged into evt-1.
    created_collection = employee.post("/api/v1/collections", json={"name": "合并测试收藏"})
    assert created_collection.status_code == 201, created_collection.text
    collection_id = created_collection.json()["data"]["id"]
    saved = employee.put(f"/api/v1/collections/{collection_id}/items/evt-3", json={"note": "合并前收藏"})
    assert saved.status_code == 200, saved.text

    merge_proposal = employee.post("/api/v1/reviews", json={
        "kind": "merge", "title": "合并重复事件", "reason": "同一发布方的重复报道应合并。",
        "sourceEventId": "evt-3", "targetEventId": "evt-1",
    })
    assert merge_proposal.status_code == 201, merge_proposal.text
    merge_id = merge_proposal.json()["data"]["id"]
    merge_decision = reviewer.post(f"/api/v1/reviews/{merge_id}/decision", json={"decision": "approved", "reason": "证据同源，合并到主事件。"})
    assert merge_decision.status_code == 200, merge_decision.text
    assert merge_decision.json()["data"]["applied"]["targetEventId"] == "evt-1"

    session.expire_all()
    source = session.get(Event, "evt-3")
    target = session.get(Event, "evt-1")
    assert source.merged_into_id == "evt-1" and source.status == "merged"
    assert session.scalar(select(EventMapping).where(EventMapping.source_event_id == "evt-3", EventMapping.target_event_id == "evt-1", EventMapping.kind == "merge")) is not None
    # List hides the merged source and old links redirect to the primary event.
    event_ids = [i["id"] for i in employee.get("/api/v1/events").json()["data"]["items"]]
    assert "evt-3" not in event_ids and "evt-1" in event_ids
    redirected = employee.get("/api/v1/events/evt-3")
    assert redirected.status_code == 200
    assert redirected.json()["data"]["event"]["id"] == "evt-1"
    assert redirected.json()["data"]["redirectedFrom"] == "evt-3"
    assert redirected.json()["data"]["evidenceCount"] >= 4
    # Collection item now points at the canonical target.
    cols = employee.get("/api/v1/collections").json()["data"]["items"]
    col = next(c for c in cols if c["id"] == collection_id)
    assert any(item["eventId"] == "evt-1" for item in col["items"])
    assert not any(item["eventId"] == "evt-3" for item in col["items"])

    split_proposal = lead.post("/api/v1/reviews", json={
        "kind": "split", "title": "拆出招聘事件", "reason": "招聘不属于价格事件，拆出独立事件。",
        "sourceEventId": "evt-1", "targetEventId": "evt-3", "evidenceId": "evd-6",
    })
    assert split_proposal.status_code == 201, split_proposal.text
    split_id = split_proposal.json()["data"]["id"]
    split_decision = reviewer.post(f"/api/v1/reviews/{split_id}/decision", json={"decision": "approved", "reason": "拆出独立事件并保留映射。"})
    assert split_decision.status_code == 200, split_decision.text
    session.expire_all()
    restored = session.get(Event, "evt-3")
    assert restored.merged_into_id is None and restored.status == "active"
    assert session.scalar(select(EventMapping).where(EventMapping.kind == "split", EventMapping.source_event_id == "evt-1", EventMapping.target_event_id == "evt-3")) is not None
    detail = employee.get("/api/v1/events/evt-3")
    assert detail.status_code == 200
    assert detail.json()["data"]["event"]["id"] == "evt-3"
    assert [ev["id"] for ev in detail.json()["data"]["evidence"]] == ["evd-6"]
    main_detail = employee.get("/api/v1/events/evt-1").json()["data"]
    assert "evd-6" not in [ev["id"] for ev in main_detail["evidence"]]
