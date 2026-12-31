from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import Delivery, InboxItem, MonitorDiff, ObjectACL, Observation, Rule
from app.services.rules_engine import preview_rule

SH = ZoneInfo("Asia/Shanghai")


def _add_rule(session, rule_id, predicate, *, quiet=None, daily_limit=100, owner_id="usr_analyst", destinations=None):
    rule = Rule(
        id=rule_id, name=f"测试规则 {rule_id}", owner_id=owner_id, scope_id="team-product", classification="internal",
        mode="event", predicate=predicate,
        destinations=destinations or [{"kind": "in_app", "channelId": "chn-inapp-product"}],
        timezone="Asia/Shanghai", quiet=quiet or {}, daily_limit=daily_limit, enabled=True, status="enabled", version=1,
    )
    session.add(rule)
    session.commit()
    return rule


def test_monitors_price_diff_compare_and_missing_values(analyst, session):
    monitor1 = analyst.post("/api/v1/monitors", json={"name": "白桦云云舟价格", "entityId": "ent-baihuayun", "productName": "云舟", "scopeId": "team-product", "regions": ["CN"], "currencies": ["CNY"], "frequency": "daily"})
    monitor2 = analyst.post("/api/v1/monitors", json={"name": "青岚 X1 价格", "entityId": "ent-qinglan", "productName": "青岚 X1", "scopeId": "team-product", "regions": ["CN"], "currencies": ["CNY"], "frequency": "daily"})
    assert monitor1.status_code == 201 and monitor2.status_code == 201, (monitor1.text, monitor2.text)
    m1 = monitor1.json()["data"]["id"]
    m2 = monitor2.json()["data"]["id"]
    context = {"field": "price", "unit": "per_1k_tokens", "currency": "CNY", "region": "CN", "billingPeriod": "monthly", "taxInclusive": False}
    first = analyst.post(f"/api/v1/monitors/{m1}/observations", json={**context, "value": 10})
    assert first.status_code == 201, first.text
    assert first.json()["data"]["diff"] is None
    changed = analyst.post(f"/api/v1/monitors/{m1}/observations", json={**context, "value": 8})
    assert changed.status_code == 201, changed.text
    diff = changed.json()["data"]["diff"]
    assert diff["comparable"] is True
    assert diff["oldNumeric"] == 10 and diff["newNumeric"] == 8
    assert diff["percentChange"] == -20.0
    assert "不代表总成本" in diff["note"]
    # Same value and context does not generate a new diff.
    unchanged = analyst.post(f"/api/v1/monitors/{m1}/observations", json={**context, "value": 8})
    assert unchanged.status_code == 201 and unchanged.json()["data"]["diff"] is None

    assert analyst.post(f"/api/v1/monitors/{m2}/observations", json={**context, "value": 5}).status_code == 201
    compare = analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun", "ent-qinglan"], "windowDays": 30})
    assert compare.status_code == 200, compare.text
    rows = {row["metric"]: row for row in compare.json()["data"]["rows"]}
    assert set(rows) == {"product", "price", "research", "partnership", "hiring", "comparison"}
    price = rows["price"]
    assert price["comparable"] is True
    assert price["cells"]["ent-baihuayun"]["value"] == 8
    assert price["cells"]["ent-qinglan"]["value"] == 5
    assert price["cells"]["ent-baihuayun"]["unit"] == "CNY / per_1k_tokens / monthly"
    assert price["cells"]["ent-baihuayun"]["missing"] is False
    assert price["cells"]["ent-baihuayun"]["eventIds"]  # price event evidence reference

    # Different currency or billing period -> not comparable, never auto-converted.
    different = analyst.post(f"/api/v1/monitors/{m2}/observations", json={"field": "price", "value": 5, "unit": "per_1k_tokens", "currency": "USD", "region": "CN", "billingPeriod": "monthly", "taxInclusive": False})
    assert different.status_code == 201
    diff2 = different.json()["data"]["diff"]
    assert diff2["comparable"] is False and diff2["percentChange"] is None
    assert "口径不一致" in diff2["note"]
    compare2 = analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun", "ent-qinglan"]}).json()["data"]
    price2 = {row["metric"]: row for row in compare2["rows"]}["price"]
    assert price2["comparable"] is False
    assert all(cell["comparable"] is False for cell in price2["cells"].values())
    assert "不可比" in (price2["note"] or "")

    # An entity without any price observation is missing, not zero.
    compare3 = analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun", "ent-qinglan-x1"]}).json()["data"]
    price3 = {row["metric"]: row for row in compare3["rows"]}["price"]
    assert price3["comparable"] is False
    missing_cell = price3["cells"]["ent-qinglan-x1"]
    assert missing_cell["missing"] is True and missing_cell["value"] is None and missing_cell["display"] == "缺失"
    assert "不补零" in missing_cell["note"] or "缺失" in missing_cell["note"]

    before_obs = session.query(Observation).count()
    before_diffs = session.query(MonitorDiff).count()
    missing = analyst.post(f"/api/v1/monitors/{m1}/observations", json={**context, "value": None})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "VALUE_MISSING"
    session.expire_all()
    assert session.query(Observation).count() == before_obs
    assert session.query(MonitorDiff).count() == before_diffs

    diffs = analyst.get(f"/api/v1/monitors/{m1}/diffs").json()["data"]
    assert diffs["total"] >= 1
    assert diffs["items"][0]["oldNumeric"] is not None and diffs["items"][0]["newNumeric"] is not None
    created = {i["id"] for i in analyst.get("/api/v1/monitors").json()["data"]["items"]}
    assert {m1, m2}.issubset(created)
    assert analyst.patch(f"/api/v1/monitors/{m1}", json={"state": "paused"}).json()["data"]["state"] == "paused"


def test_topic_manual_exclusion_precedence_and_visibility(employee, analyst):
    detail = analyst.get("/api/v1/topics/topic-inference-cost")
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    final_ids = [e["id"] for e in data["events"]]
    assert "evt-1" in final_ids and "evt-4" in final_ids
    assert "evt-2" not in final_ids  # manually excluded wins even if auto/exclusion rules differ
    assert [e["id"] for e in data["excluded"]] == ["evt-2"]
    assert all(e["includeMode"] == "manual" for e in data["manual"])
    assert data["manualExclusionWins"] is True
    assert any(e["id"] == "evt-1" and e["includeMode"] == "auto" for e in data["autoMatched"])

    # Remove the manual exclusion -> the event appears as manually included (not excluded).
    included = analyst.post("/api/v1/topics/topic-inference-cost/events", json={"eventId": "evt-2", "excluded": False, "reason": "恢复纳入"})
    assert included.status_code == 200, included.text
    after = analyst.get("/api/v1/topics/topic-inference-cost").json()["data"]
    assert "evt-2" in [e["id"] for e in after["events"]]
    assert after["excludedCount"] == 0
    re_excluded = analyst.post("/api/v1/topics/topic-inference-cost/events", json={"eventId": "evt-2", "excluded": True, "reason": "再次排除"})
    assert re_excluded.status_code == 200
    assert "evt-2" not in [e["id"] for e in analyst.get("/api/v1/topics/topic-inference-cost").json()["data"]["events"]]

    # Employees can read the company topic but cannot change or include restricted events.
    assert employee.get("/api/v1/topics/topic-inference-cost").status_code == 200
    assert employee.patch("/api/v1/topics/topic-inference-cost", json={"description": "越权修改"}).status_code == 403
    assert employee.post("/api/v1/topics/topic-inference-cost/events", json={"eventId": "evt-5", "excluded": False}).status_code in (403, 404)
    assert analyst.post("/api/v1/topics/topic-inference-cost/events", json={"eventId": "evt-5", "excluded": False}).status_code == 404


def test_entities_timeline_compare_and_create_guards(employee, analyst):
    entity = employee.get("/api/v1/entities/ent-baihuayun")
    assert entity.status_code == 200, entity.text
    data = entity.json()["data"]
    assert data["canonicalName"] == "白桦云"
    assert "白桦云科技" in data["aliases"] and "BirchCloud" in data["aliases"]
    assert any(p["id"] == "ent-yunzhou" for p in data["products"])
    assert len(data["timeline"]) >= 2
    assert data["watched"] is True  # seed follows Baihuayun

    created = analyst.post("/api/v1/entities", json={"type": "company", "canonicalName": "星海实验室", "domain": "xinghai.example", "aliases": ["星海"], "qualifiers": {"region": "CN"}, "scopeId": "team-product"})
    assert created.status_code == 201, created.text
    new_id = created.json()["data"]["id"]
    child = analyst.post("/api/v1/entities", json={"type": "product", "canonicalName": "星海一号", "parentId": new_id, "scopeId": "team-product"})
    assert child.status_code == 201
    parent_detail = analyst.get(f"/api/v1/entities/{new_id}").json()["data"]
    assert any(p["id"] == child.json()["data"]["id"] for p in parent_detail["products"])
    assert employee.post("/api/v1/entities", json={"type": "company", "canonicalName": "无权创建", "scopeId": "team-product"}).status_code == 403
    assert employee.get("/api/v1/entities/does-not-exist").status_code == 404
    assert analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun"]}).status_code == 422
    assert analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun", "ent-baihuayun"]}).status_code == 422
    assert analyst.post("/api/v1/compare", json={"entityIds": ["ent-baihuayun", "missing-entity"]}).status_code == 404


def test_rule_preview_is_side_effect_free_and_explains_suppression(analyst, session):
    before_deliveries = session.query(Delivery).count()
    before_inbox = session.query(InboxItem).count()
    real_now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    daytime_dt = real_now.replace(hour=2, minute=0)
    quiet_dt = real_now.replace(hour=15, minute=0)
    daytime = daytime_dt.isoformat()  # 10:00 Asia/Shanghai
    price_rule = analyst.post("/api/v1/rules/preview", json={"ruleId": "rule-demo-price", "now": daytime, "lookbackDays": 14})
    assert price_rule.status_code == 200, price_rule.text
    p = price_rule.json()["data"]
    assert p["matched"] == 1 and p["immediate"] == 1 and p["deferred"] == 0 and p["sent"] == 0 and p["written"] == 0
    assert p["dryRun"] is True and p["sideEffects"] == 0

    quiet = analyst.post("/api/v1/rules/preview", json={
        "predicate": {"field": "score", "op": "gte", "value": 0}, "scopeId": "team-product",
        "timezone": "Asia/Shanghai", "quiet": {"from": "22:00", "to": "08:00"}, "dailyLimit": 10,
        "lookbackDays": 14, "now": quiet_dt.isoformat(),  # 23:00 local
    })
    assert quiet.status_code == 200, quiet.text
    q = quiet.json()["data"]
    assert q["matched"] == 4 and q["immediate"] == 0 and q["deferred"] == 4 and q["sent"] == 0
    assert q["nextDeferredAt"] and (quiet_dt.date() + timedelta(days=1)).isoformat() in q["nextDeferredAt"]

    limited = analyst.post("/api/v1/rules/preview", json={
        "predicate": {"field": "score", "op": "gte", "value": 0}, "scopeId": "team-product",
        "timezone": "Asia/Shanghai", "quiet": {}, "dailyLimit": 2, "lookbackDays": 14, "now": daytime,
    }).json()["data"]
    assert limited["matched"] == 4 and limited["immediate"] == 2 and limited["suppressed"] == 2
    assert limited["reasons"].get("daily_limit") == 2 and limited["sent"] == 0

    exclude = analyst.post("/api/v1/rules/preview", json={
        "predicate": {"all": [{"field": "score", "op": "gte", "value": 0}], "exclude": [{"field": "keyword", "op": "contains", "value": "招聘"}]},
        "scopeId": "team-product", "timezone": "Asia/Shanghai", "quiet": {}, "dailyLimit": 10, "lookbackDays": 14, "now": daytime,
    }).json()["data"]
    assert exclude["matched"] == 3
    assert all("招聘" not in s["title"] for s in exclude["samples"])

    bad = analyst.post("/api/v1/rules/preview", json={"predicate": {"field": "malicious", "op": "eq", "value": 1}})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "PREDICATE_INVALID"
    bad_rule = analyst.post("/api/v1/rules", json={"name": "非法规则", "scopeId": "team-product", "predicate": {"field": "score", "op": "eval", "value": "1"}})
    assert bad_rule.status_code == 422
    session.expire_all()
    assert session.query(Delivery).count() == before_deliveries
    assert session.query(InboxItem).count() == before_inbox

    # Unit-level pure check for the same engine function.
    unit = preview_rule(rule={"predicate": {"field": "score", "op": "gte", "value": 0}, "timezone": "Asia/Shanghai", "quiet": {"from": "22:00", "to": "08:00"}, "daily_limit": 10}, documents=[{"eventId": "e1", "score": 80, "title": "t", "visible": True}], now=datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc))
    assert unit["deferred"] == 1 and unit["immediate"] == 0 and unit["sent"] == 0


def test_rule_create_patch_defaults_revision_and_version_conflict(analyst, employee):
    created = analyst.post("/api/v1/rules", json={"name": "临时测试规则", "scopeId": "team-product", "predicate": {"field": "score", "op": "gte", "value": 80}, "destinations": [{"kind": "in_app"}]})
    assert created.status_code == 201, created.text
    rule = created.json()["data"]
    assert rule["enabled"] is False and rule["status"] == "draft" and rule["version"] == 1
    rid = rule["id"]
    patched = analyst.patch(f"/api/v1/rules/{rid}", json={"enabled": True, "expectedVersion": 1, "dailyLimit": 5})
    assert patched.status_code == 200, patched.text
    p = patched.json()["data"]
    assert p["enabled"] is True and p["status"] == "enabled" and p["version"] == 2 and p["dailyLimit"] == 5
    stale = analyst.patch(f"/api/v1/rules/{rid}", json={"dailyLimit": 7, "expectedVersion": 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    assert stale.json()["error"]["currentVersion"] == 2
    assert employee.patch(f"/api/v1/rules/{rid}", json={"enabled": False}).status_code == 403
    matches = analyst.get(f"/api/v1/rules/{rid}/matches")
    assert matches.status_code == 200 and matches.json()["data"]["noExternalSend"] is True


def test_rule_evaluate_two_rules_dedupe_delivery_and_inbox(analyst, session):
    rule_a = _add_rule(session, "rule-test-a", {"field": "score", "op": "gte", "value": 0})
    rule_b = _add_rule(session, "rule-test-b", {"field": "score", "op": "gte", "value": 50})
    now_day = "2026-12-30T02:00:00+00:00"  # 10:00 local, not quiet
    first = analyst.post("/api/v1/rules/rule-test-a/evaluate", json={"now": now_day})
    assert first.status_code == 200, first.text
    a_data = first.json()["data"]
    assert a_data["matched"] == 4 and a_data["immediate"] == 16 and a_data["delivered"] == 16
    session.expire_all()
    deliveries_after_a = session.query(Delivery).all()
    assert len(deliveries_after_a) == 16
    assert all(d.kind == "alert" and d.state == "delivered" and d.channel_id == "chn-inapp-product" for d in deliveries_after_a)
    keys = [d.delivery_key for d in deliveries_after_a]
    assert len(keys) == len(set(keys))
    inbox_after_a = session.query(InboxItem).count()

    second = analyst.post("/api/v1/rules/rule-test-b/evaluate", json={"now": now_day})
    assert second.status_code == 200, second.text
    b_data = second.json()["data"]
    assert b_data["immediate"] == 0 and b_data["deduplicated"] == 16
    session.expire_all()
    assert session.query(Delivery).count() == 16
    assert session.query(InboxItem).count() == inbox_after_a, "duplicate rule hit must not create duplicate inbox items"
    sample = session.scalar(select(Delivery).where(Delivery.event_id == "evt-1", Delivery.recipient_user_id == "usr_employee"))
    assert set(sample.reason["ruleIds"]) == {"rule-test-a", "rule-test-b"}
    assert "rule-test-b" in {e["ruleId"] for e in sample.reason["reasons"]}

    third = analyst.post("/api/v1/rules/rule-test-a/evaluate", json={"now": now_day})
    assert third.json()["data"]["deduplicated"] == 16 and third.json()["data"]["immediate"] == 0

    # Retry safety: another user's delivery is hidden, and unknown results are never blindly retried.
    assert analyst.get(f"/api/v1/deliveries/{sample.id}").status_code == 404
    assert analyst.get("/api/v1/deliveries/does-not-exist").status_code == 404
    analyst_sample = session.scalar(select(Delivery).where(Delivery.event_id == "evt-1", Delivery.recipient_user_id == "usr_analyst"))
    analyst_sample.state = "unknown"
    session.commit()
    unknown_retry = analyst.post(f"/api/v1/deliveries/{analyst_sample.id}/retry", json={})
    assert unknown_retry.status_code == 409
    assert unknown_retry.json()["error"]["code"] == "DELIVERY_STATE_UNKNOWN"


def test_rule_evaluate_quiet_digest_flush_rechecks_access_and_dedupes(analyst, employee, session):
    _add_rule(session, "rule-test-quiet", {"field": "score", "op": "gte", "value": 0}, quiet={"from": "22:00", "to": "08:00"}, daily_limit=100)
    evening = "2026-12-30T15:00:00+00:00"  # 23:00 Shanghai
    first = analyst.post("/api/v1/rules/rule-test-quiet/evaluate", json={"now": evening})
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["matched"] == 4
    assert data["deferred"] == 16 and data["scheduled"] == 16
    assert data["immediate"] == 0 and data["delivered"] == 0 and data["inboxCreated"] == 0
    session.expire_all()
    digests = session.scalars(select(Delivery).where(Delivery.rule_id == "rule-test-quiet", Delivery.kind == "digest")).all()
    assert len(digests) == 4 and all(d.state == "scheduled" for d in digests)
    assert all(d.scheduled_for is not None for d in digests)
    assert all(d.scheduled_for.strftime("%Y-%m-%dT%H:%M") in ("2026-12-31T00:00", "2026-12-31T00:00:00") or "2026-12-31" in str(d.scheduled_for) for d in digests)
    employee_inbox_before = session.query(InboxItem).filter(InboxItem.user_id == "usr_employee").count()
    assert employee_inbox_before == 1  # seed only; scheduled digest has not delivered yet

    # Revoke employee access to evt-1 before the 08:00 digest delivery.
    session.add(ObjectACL(object_type="event", object_id="evt-1", user_id="usr_employee", effect="deny"))
    session.commit()
    morning = "2026-12-31T00:00:00+00:00"  # 08:00 Shanghai
    delivered = analyst.post("/api/v1/rules/rule-test-quiet/evaluate", json={"now": morning})
    assert delivered.status_code == 200, delivered.text
    d = delivered.json()["data"]
    assert d["deliveredDigests"] == 4
    assert d["immediate"] == 0 and d["scheduled"] == 0
    # Employee loses evt-1, so its digest has 3 items; other recipients still get 4.
    session.expire_all()
    digests = session.scalars(select(Delivery).where(Delivery.rule_id == "rule-test-quiet", Delivery.kind == "digest")).all()
    assert all(x.state == "delivered" for x in digests)
    employee_digest = next(x for x in digests if x.recipient_user_id == "usr_employee")
    assert len(employee_digest.payload["items"]) == 3
    assert all(i["eventId"] != "evt-1" for i in employee_digest.payload["items"])
    assert session.query(Delivery).filter(Delivery.rule_id == "rule-test-quiet", Delivery.kind == "alert").count() == 0
    items = employee.get("/api/v1/inbox").json()["data"]["items"]
    digest_items = [i for i in items if "摘要" in i["title"]]
    assert len(digest_items) == 1 and "3 条更新" in digest_items[0]["title"]
    assert "单价下调 20%" not in digest_items[0]["body"], "redacted/unauthorized title or count must not leak"
    inbox_after_morning = session.query(InboxItem).count()

    # Re-evaluating inside quiet hours or after 08:00 never creates a second alert/digest for the same revision.
    afternoon = "2026-12-31T02:30:00+00:00"  # 10:30 local same day
    again = analyst.post("/api/v1/rules/rule-test-quiet/evaluate", json={"now": afternoon}).json()["data"]
    assert again["immediate"] == 0 and again["scheduled"] == 0 and again["digest"] == 0
    assert again["deduplicated"] >= 15
    session.expire_all()
    assert session.query(InboxItem).count() == inbox_after_morning
    night_again = "2026-12-31T15:00:00+00:00"
    third = analyst.post("/api/v1/rules/rule-test-quiet/evaluate", json={"now": night_again}).json()["data"]
    assert third["scheduled"] == 0 and third["digest"] == 0 and third["immediate"] == 0
    assert session.query(Delivery).filter(Delivery.rule_id == "rule-test-quiet").count() == 4


def test_inbox_snapshot_read_does_not_swallow_new_items(employee, session):
    listing = employee.get("/api/v1/inbox").json()["data"]
    assert listing["total"] >= 1 and listing["lastItemId"]
    snapshot = listing["lastItemId"]
    old_ids = [i["id"] for i in listing["items"]]
    assert all(i["readAt"] is None for i in listing["items"])

    new_item = InboxItem(
        user_id="usr_employee", kind="update", title="快照之后的新到内容", body="不应被旧快照吞掉",
        dedupe_key="test:inbox:after-snapshot", event_id="evt-2", event_revision_id="evr-2",
    )
    session.add(new_item)
    session.commit()
    new_id = new_item.id

    marked = employee.post("/api/v1/inbox/read", json={"snapshot": snapshot})
    assert marked.status_code == 200, marked.text
    assert marked.json()["data"]["updated"] >= 1
    session.expire_all()
    assert session.get(InboxItem, snapshot).read_at is not None
    assert session.get(InboxItem, new_id).read_at is None
    unread = employee.get("/api/v1/inbox", params={"unread": True}).json()["data"]
    assert any(i["id"] == new_id for i in unread["items"])
    assert all(i["id"] != snapshot for i in unread["items"])

    # ids-only marks exactly the requested items; a second call is idempotent.
    by_ids = employee.post("/api/v1/inbox/read", json={"ids": [new_id]})
    assert by_ids.status_code == 200 and by_ids.json()["data"]["updated"] == 1
    assert employee.post("/api/v1/inbox/read", json={"ids": [new_id]}).json()["data"]["updated"] == 0
    remaining = employee.get("/api/v1/inbox", params={"unread": True}).json()["data"]
    assert remaining["total"] == 0
    # Another user's ID in ids is ignored, never marked.
    other_item = InboxItem(user_id="usr_analyst", kind="update", title="分析员的通知", dedupe_key="test:inbox:other", event_id="evt-1", event_revision_id="evr-1")
    session.add(other_item)
    session.commit()
    other_id = other_item.id
    ignored = employee.post("/api/v1/inbox/read", json={"ids": [other_id]})
    assert ignored.status_code == 200 and ignored.json()["data"]["updated"] == 0
    session.expire_all()
    assert session.get(InboxItem, other_id).read_at is None
