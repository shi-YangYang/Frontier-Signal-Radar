from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Delivery, Event, EventRevision, OutboxEvent, Reading, Watch


def test_search_phrases_exclusion_fields_and_invalid_query(employee):
    response = employee.post("/api/v1/search", json={"q": '"推理 API" -招聘', "sort": "relevance", "limit": 20})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert any("短语" in item for item in data["explained"])
    assert any("排除" in item for item in data["explained"])
    event_ids = [item["id"] for item in data["groups"]["events"]["items"]]
    assert "evt-1" in event_ids and "evt-3" not in event_ids
    assert data["groups"]["events"]["total"] >= 1

    recent = (datetime.now(timezone.utc) - timedelta(days=1, hours=1)).date().isoformat()
    filtered = employee.post("/api/v1/search", json={"q": f"云舟 after:{recent}", "limit": 20})
    assert filtered.status_code == 200, filtered.text
    filtered_ids = [item["id"] for item in filtered.json()["data"]["groups"]["events"]["items"]]
    assert "evt-1" in filtered_ids
    assert "evt-4" not in filtered_ids  # older than the after date

    bad_quotes = employee.post("/api/v1/search", json={"q": '"未闭合短语 云舟'})
    assert bad_quotes.status_code == 422
    err = bad_quotes.json()["error"]
    assert err["code"] == "QUERY_INVALID" and err["fieldErrors"][0]["position"] >= 0
    assert employee.post("/api/v1/search", json={"q": "云舟 OR 白桦云"}).status_code == 422
    assert employee.post("/api/v1/search", json={"q": "after:not-a-date 云舟"}).status_code == 422
    assert employee.post("/api/v1/search", json={"q": "unknownfield:foo 云舟"}).status_code == 422
    assert employee.post("/api/v1/search", json={"q": "   "}).status_code == 422

    link_only = employee.post("/api/v1/search", json={"q": "社区讨论"}).json()["data"]
    posts = [p for p in link_only["groups"]["posts"]["items"] if p["id"] == "post-3"]
    assert posts and posts[0]["contentLevel"] == "link_only"
    assert "content" not in posts[0] and "quote" not in posts[0]
    # No inaccessible restricted material in event or post groups.
    restricted_search = employee.post("/api/v1/search", json={"q": "芯片流片"}).json()["data"]
    assert restricted_search["groups"]["events"]["total"] == 0
    assert restricted_search["groups"]["posts"]["total"] == 0


def test_saved_views_are_private_and_deletable(employee, analyst):
    created = employee.post("/api/v1/views", json={"name": "价格高影响", "kind": "search", "query": {"q": "价格", "sort": "importance", "filters": {}}, "snapshot": {"scopeId": "team-product"}})
    assert created.status_code == 201, created.text
    view_id = created.json()["data"]["id"]
    assert any(v["id"] == view_id for v in employee.get("/api/v1/views").json()["data"]["items"])
    assert all(v["id"] != view_id for v in analyst.get("/api/v1/views").json()["data"]["items"])
    assert analyst.delete(f"/api/v1/views/{view_id}").status_code == 404
    assert employee.delete(f"/api/v1/views/{view_id}").status_code == 200
    assert all(v["id"] != view_id for v in employee.get("/api/v1/views").json()["data"]["items"])


def test_collections_readings_preferences_and_onboarding(employee, analyst, session):
    created = employee.post("/api/v1/collections", json={"name": "稍后读", "description": "先收藏"})
    assert created.status_code == 201, created.text
    col_id = created.json()["data"]["id"]
    assert employee.post("/api/v1/collections", json={"name": "稍后读"}).status_code == 409

    put = employee.put(f"/api/v1/collections/{col_id}/items/evt-1", json={"note": "先看公告"})
    assert put.status_code == 200, put.text
    assert put.json()["data"]["eventId"] == "evt-1"
    updated = employee.put(f"/api/v1/collections/{col_id}/items/evt-1", json={"note": "更新后的笔记"})
    assert updated.status_code == 200 and updated.json()["data"]["note"] == "更新后的笔记"
    assert employee.put(f"/api/v1/collections/{col_id}/items/evt-5", json={}).status_code == 404
    # Another user cannot add to or mutate someone else's collection.
    assert analyst.put(f"/api/v1/collections/{col_id}/items/evt-2", json={}).status_code == 404
    cols = employee.get("/api/v1/collections").json()["data"]["items"]
    col = next(c for c in cols if c["id"] == col_id)
    assert col["itemCount"] == 1
    assert col["items"][0]["event"]["id"] == "evt-1" and col["items"][0]["note"] == "更新后的笔记"

    read = employee.put("/api/v1/me/reading/evt-1", json={"readRev": 1})
    assert read.status_code == 200 and read.json()["data"]["unread"] is False
    # Simulate a new event revision: the existing reading is bound to rev 1, so hasUpdate becomes true.
    session.add(EventRevision(event_id="evt-1", rev=2, headline="白桦云将云舟推理 API 单价下调 20%", summary="更新说明", facts=[], unresolved=[], status="active", score=86, score_components={}, verification="verified", change_reason="测试修订", created_by="usr_analyst"))
    event = session.get(Event, "evt-1")
    event.current_rev = 2
    session.commit()
    detail = employee.get("/api/v1/events/evt-1").json()["data"]
    assert detail["event"]["currentRev"] == 2
    assert detail["event"]["hasUpdate"] is True and detail["event"]["unread"] is True
    history = employee.get("/api/v1/me/history").json()["data"]
    entry = next(i for i in history["items"] if i["eventId"] == "evt-1")
    assert entry["readRev"] == 1 and entry["hasUpdate"] is True
    read2 = employee.put("/api/v1/me/reading/evt-1", json={"readRev": 2})
    assert read2.json()["data"]["hasUpdate"] is False
    assert employee.put("/api/v1/me/reading/evt-5", json={}).status_code == 404

    before_pref = employee.get("/api/v1/me/preferences").json()["data"]
    patched = employee.patch("/api/v1/me/preferences", json={
        "density": "compact", "theme": "dark", "timezone": "Asia/Tokyo",
        "quietStart": "23:00", "quietEnd": "07:30", "reducedTopics": ["topic-inference-cost"],
        "onboardingDone": True, "language": "zh-CN", "digestMode": "balanced",
    })
    assert patched.status_code == 200, patched.text
    pref = patched.json()["data"]
    assert pref["density"] == "compact" and pref["theme"] == "dark" and pref["timezone"] == "Asia/Tokyo"
    assert pref["quietStart"] == "23:00" and pref["quietEnd"] == "07:30"
    assert pref["reducedTopics"] == ["topic-inference-cost"] and pref["onboardingDone"] is True
    assert employee.patch("/api/v1/me/preferences", json={"timezone": "Not/AZone"}).status_code == 422
    assert employee.patch("/api/v1/me/preferences", json={"theme": "neon"}).status_code == 422
    assert before_pref["userId"] == "usr_employee"

    session.expire_all()
    delivery_count = session.query(Delivery).count()
    outbox_count = session.query(OutboxEvent).count()
    onboard = employee.post("/api/v1/preferences/onboarding", json={"topics": ["topic-inference-cost"], "sources": ["src-demo-rss"], "language": "zh-CN", "notify": False})
    assert onboard.status_code == 200, onboard.text
    data = onboard.json()["data"]
    assert data["onboardingDone"] is True and data["savedTopics"] == 1 and data["savedSources"] == 1
    assert data["externalDelivery"] is False
    session.expire_all()
    assert session.query(Delivery).count() == delivery_count
    assert session.query(OutboxEvent).count() == outbox_count
    watches = {(w.target_type, w.target_id) for w in session.scalars(select(Watch).where(Watch.user_id == "usr_employee")).all()}
    assert ("topic", "topic-inference-cost") in watches and ("source", "src-demo-rss") in watches


def test_me_aggregate_watches_and_follow_semantics(employee, analyst):
    event_watch = employee.post("/api/v1/watches", json={"targetType": "event", "targetId": "evt-2", "mode": "both"})
    assert event_watch.status_code == 200, event_watch.text
    watch_id = event_watch.json()["data"]["id"]
    assert employee.post("/api/v1/watches", json={"targetType": "event", "targetId": "evt-5"}).status_code == 404
    keyword = employee.post("/api/v1/watches", json={"targetType": "keyword", "targetId": "推理", "label": "推理关键词"})
    assert keyword.status_code == 200 and keyword.json()["data"]["targetAvailable"] is True

    events = employee.get("/api/v1/events", params={"view": "mine"}).json()["data"]
    assert "evt-2" in [i["id"] for i in events["items"]]
    evt2 = next(i for i in events["items"] if i["id"] == "evt-2")
    assert evt2["followed"] is True and "已关注" in evt2["reasons"]

    me = employee.get("/api/v1/me").json()["data"]
    for key in ("user", "preferences", "collections", "views", "watches", "history"):
        assert key in me
    assert any(w["id"] == watch_id for w in me["watches"])
    assert analyst.delete(f"/api/v1/watches/{watch_id}").status_code == 404
    assert employee.delete(f"/api/v1/watches/{watch_id}").status_code == 200
    assert all(w["id"] != watch_id for w in employee.get("/api/v1/watches").json()["data"]["items"])
