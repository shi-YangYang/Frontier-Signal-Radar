from __future__ import annotations

from sqlalchemy import select

from app.models import Delivery, InboxItem, Membership, Rule


def _add_rule(session, rule_id, predicate, *, quiet=None, daily_limit=100):
    rule = Rule(
        id=rule_id, name=f"测试规则 {rule_id}", owner_id="usr_analyst", scope_id="team-product", classification="internal",
        mode="event", predicate=predicate, destinations=[{"kind": "in_app", "channelId": "chn-inapp-product"}],
        timezone="Asia/Shanghai", quiet=quiet or {}, daily_limit=daily_limit, enabled=True, status="enabled", version=1,
    )
    session.add(rule)
    session.commit()
    return rule


def test_search_field_filters_for_entity_topic_and_source(employee, analyst):
    by_entity = employee.post("/api/v1/search", json={"q": "云舟", "filters": {"entity": "白桦云"}})
    assert by_entity.status_code == 200, by_entity.text
    ids = {i["id"] for i in by_entity.json()["data"]["groups"]["events"]["items"]}
    assert "evt-1" in ids and "evt-2" in ids and "evt-4" not in ids

    by_query_field = employee.post("/api/v1/search", json={"q": "entity:白桦云", "limit": 20})
    assert by_query_field.status_code == 200, by_query_field.text
    ids_field = {i["id"] for i in by_query_field.json()["data"]["groups"]["events"]["items"]}
    assert {"evt-1", "evt-2", "evt-3"}.issubset(ids_field) and "evt-4" not in ids_field

    by_topic = employee.post("/api/v1/search", json={"q": "云舟 topic:推理成本"})
    assert by_topic.status_code == 200, by_topic.text
    topic_ids = {i["id"] for i in by_topic.json()["data"]["groups"]["events"]["items"]}
    assert "evt-1" in topic_ids
    # evt-2 is manually excluded from the topic, so it must not match the topic filter.
    assert "evt-2" not in topic_ids

    by_source = employee.post("/api/v1/search", json={"q": "云舟 source:src-demo-rss"})
    assert by_source.status_code == 200, by_source.text
    source_ids = {i["id"] for i in by_source.json()["data"]["groups"]["events"]["items"]}
    assert "evt-1" in source_ids
    source_by_name = employee.post("/api/v1/search", json={"q": "云舟 source:白桦云官方博客（演示）"})
    assert source_by_name.status_code == 200
    assert "evt-1" in {i["id"] for i in source_by_name.json()["data"]["groups"]["events"]["items"]}

    # Multiple values for one field are a union; different fields intersect.
    created_topic = analyst.post("/api/v1/topics", json={"name": "批处理效率", "scopeId": "team-product", "include": {"keywords": ["批处理"]}})
    assert created_topic.status_code == 201, created_topic.text
    union = employee.post("/api/v1/search", json={"q": "云舟 topic:推理成本 topic:批处理效率"})
    assert union.status_code == 200
    union_ids = {i["id"] for i in union.json()["data"]["groups"]["events"]["items"]}
    assert "evt-1" in union_ids and "evt-2" in union_ids and "evt-3" not in union_ids


def test_empty_pack_matches_nothing_and_never_falls_back_to_all(analyst):
    emptied = analyst.put("/api/v1/packs/pack-demo-core/members", json={"sourceIds": []})
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["data"]["sourceCount"] == 0 and emptied.json()["data"]["empty"] is True
    impact = analyst.get("/api/v1/packs/pack-demo-core/impact").json()["data"]
    assert impact["empty"] is True and impact["matchesAll"] is False and "零条" in impact["note"]

    preview = analyst.post("/api/v1/rules/preview", json={
        "predicate": {"field": "packId", "op": "eq", "value": "pack-demo-core"},
        "scopeId": "team-product", "timezone": "Asia/Shanghai", "quiet": {}, "dailyLimit": 10,
        "lookbackDays": 14, "now": "2026-12-30T02:00:00+00:00",
    })
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert data["matched"] == 0 and data["immediate"] == 0 and data["deferred"] == 0
    assert data["samples"] == [] and data["sent"] == 0

    # Restoring a member makes the pack match its source's events again.
    restored = analyst.put("/api/v1/packs/pack-demo-core/members", json={"sourceIds": ["src-demo-rss"]})
    assert restored.status_code == 200 and restored.json()["data"]["sourceCount"] == 1
    preview2 = analyst.post("/api/v1/rules/preview", json={
        "predicate": {"field": "packId", "op": "eq", "value": "pack-demo-core"},
        "scopeId": "team-product", "timezone": "Asia/Shanghai", "quiet": {}, "dailyLimit": 10,
        "lookbackDays": 14, "now": "2026-12-30T02:00:00+00:00",
    }).json()["data"]
    assert preview2["matched"] >= 1


def test_delivery_retry_states_admin_redaction_and_access_recheck(analyst, admin, employee, session):
    _add_rule(session, "rule-retry-test", {"field": "score", "op": "gte", "value": 0})
    response = analyst.post("/api/v1/rules/rule-retry-test/evaluate", json={"now": "2026-12-30T02:00:00+00:00"})
    assert response.status_code == 200, response.text
    session.expire_all()
    analyst_delivery = session.scalar(select(Delivery).where(Delivery.rule_id == "rule-retry-test", Delivery.event_id == "evt-1", Delivery.recipient_user_id == "usr_analyst"))
    employee_delivery = session.scalar(select(Delivery).where(Delivery.rule_id == "rule-retry-test", Delivery.event_id == "evt-1", Delivery.recipient_user_id == "usr_employee"))
    assert analyst_delivery and employee_delivery

    own = analyst.get(f"/api/v1/deliveries/{analyst_delivery.id}")
    assert own.status_code == 200
    assert own.json()["data"]["redacted"] is False and own.json()["data"]["payload"]["title"]
    assert employee.get(f"/api/v1/deliveries/{analyst_delivery.id}").status_code == 404
    redacted = admin.get(f"/api/v1/deliveries/{employee_delivery.id}")
    assert redacted.status_code == 200, redacted.text
    red = redacted.json()["data"]
    assert red["redacted"] is True
    assert red["payload"]["title"] == "[redacted]"
    assert "白桦云" not in str(red["payload"])
    assert "secret" not in str(red["payload"]).lower()

    delivered_retry = analyst.post(f"/api/v1/deliveries/{analyst_delivery.id}/retry", json={})
    assert delivered_retry.status_code == 409
    assert delivered_retry.json()["error"]["code"] == "INVALID_DELIVERY_STATE"

    analyst_delivery.state = "unknown"
    session.commit()
    unknown = analyst.post(f"/api/v1/deliveries/{analyst_delivery.id}/retry", json={})
    assert unknown.status_code == 409
    assert unknown.json()["error"]["code"] == "DELIVERY_STATE_UNKNOWN"
    session.expire_all()
    assert session.get(Delivery, analyst_delivery.id).state == "unknown", "unknown deliveries must not be retried or mutated"

    session.expire_all()
    inbox_before_retry = session.query(InboxItem).filter(InboxItem.user_id == "usr_analyst", InboxItem.event_id == "evt-1").count()
    session.get(Delivery, analyst_delivery.id).state = "failed"
    session.commit()
    retried = analyst.post(f"/api/v1/deliveries/{analyst_delivery.id}/retry", json={})
    assert retried.status_code == 200, retried.text
    retry_data = retried.json()["data"]
    assert retry_data["state"] == "delivered" and retry_data["attemptCount"] == 2
    assert any(r["state"] == "delivered" for r in retry_data["receipts"])
    session.expire_all()
    inbox_count = session.query(InboxItem).filter(InboxItem.user_id == "usr_analyst", InboxItem.event_id == "evt-1").count()
    assert inbox_count == inbox_before_retry, "retry must not duplicate inbox notifications"

    # Before retrying a failed delivery, access is re-checked; revocation cancels the retry.
    membership = session.scalar(select(Membership).where(Membership.user_id == "usr_analyst", Membership.scope_id == "team-product"))
    session.get(Delivery, analyst_delivery.id).state = "failed"
    session.commit()
    no_access_setup = session.scalar(select(Delivery).where(Delivery.rule_id == "rule-retry-test", Delivery.event_id == "evt-2", Delivery.recipient_user_id == "usr_analyst"))
    no_access_setup.state = "failed"
    session.delete(membership)
    session.commit()
    denied = analyst.post(f"/api/v1/deliveries/{no_access_setup.id}/retry", json={})
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "NO_ACCESS"
    session.expire_all()
    assert session.get(Delivery, no_access_setup.id).state == "cancelled"


def test_submissions_create_list_scope_and_duplicate(employee, analyst, reviewer, admin, eng, session):
    created = employee.post("/api/v1/submissions", json={"url": "https://example.com/intel/1?utm_source=test", "title": "公开情报线索", "reason": "与推理成本相关", "channel": "web", "scopeId": "team-product"})
    assert created.status_code == 201, created.text
    first = created.json()["data"]
    assert first["status"] == "pending" and first["scopeId"] == "team-product" and first["linkedEventId"] is None
    assert "utm_source" not in first["url"], "tracking params should be stripped in canonical link"
    duplicate = employee.post("/api/v1/submissions", json={"url": "https://example.com/intel/1", "title": "重复线索", "reason": "再次提交", "scopeId": "team-product"})
    assert duplicate.status_code == 201
    assert duplicate.json()["data"]["duplicateOf"] == first["id"]

    own = employee.get("/api/v1/submissions").json()["data"]
    assert own["total"] == 2 and all(i["id"] in {first["id"], duplicate.json()["data"]["id"]} for i in own["items"])
    # Another regular user doesn't see someone else's submissions; reviewers can see readable scopes.
    assert analyst.get("/api/v1/submissions").json()["data"]["total"] == 0
    assert reviewer.get("/api/v1/submissions", params={"scopeId": "team-product"}).json()["data"]["total"] >= 2
    # Admin is not a product-team member, so team-scoped submissions stay hidden by scope.
    assert all(i["id"] != first["id"] for i in admin.get("/api/v1/submissions").json()["data"]["items"])
    # A user outside the scope cannot submit into it.
    assert eng.post("/api/v1/submissions", json={"url": "https://example.com/x", "title": "越权提交", "reason": "x", "scopeId": "team-product"}).status_code == 404
    bad = employee.post("/api/v1/submissions", json={"url": "ftp://example.com/x", "title": "非法链接", "reason": "x"})
    assert bad.status_code == 422
    assert employee.post("/api/v1/submissions", json={"url": "https://example.com/x", "title": "", "reason": ""}).status_code == 422
    audit_rows = admin.get("/api/v1/audit", params={"action": "submission.create"}).json()["data"]
    assert audit_rows["total"] >= 2
    assert "与推理成本相关" not in str(audit_rows) and "公开情报线索" not in str(audit_rows)


def test_rule_evaluate_daily_limit_uses_frozen_now_and_dedupes(analyst, session):
    _add_rule(session, "rule-limit-test", {"field": "score", "op": "gte", "value": 0}, quiet={}, daily_limit=2)
    frozen_day = "2030-01-01T02:00:00+00:00"  # 10:00 Asia/Shanghai, far from wall clock
    first = analyst.post("/api/v1/rules/rule-limit-test/evaluate", json={"now": frozen_day})
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["matched"] == 4
    # Four recipients × two immediate alerts each; the remaining two events per recipient go to one digest.
    assert data["immediate"] == 8 and data["delivered"] == 8
    assert data["digest"] == 8 and data["scheduled"] == 8
    assert data["reasons"].get("daily_limit") == 8
    session.expire_all()
    alerts = session.scalars(select(Delivery).where(Delivery.rule_id == "rule-limit-test", Delivery.kind == "alert")).all()
    digests = session.scalars(select(Delivery).where(Delivery.rule_id == "rule-limit-test", Delivery.kind == "digest")).all()
    assert len(alerts) == 8 and len(digests) == 4
    assert all(d.state == "scheduled" and len(d.payload["items"]) == 2 for d in digests)
    # Scheduled digest time is the next local 08:00 after the frozen instant.
    assert all(d.scheduled_for.strftime("%Y-%m-%d %H:%M") == "2030-01-02 00:00" for d in digests)
    inbox_count = session.query(InboxItem).count()

    repeat = analyst.post("/api/v1/rules/rule-limit-test/evaluate", json={"now": frozen_day})
    assert repeat.status_code == 200
    again = repeat.json()["data"]
    assert again["immediate"] == 0 and again["scheduled"] == 0 and again["digest"] == 0
    assert again["deduplicated"] == 16
    session.expire_all()
    assert session.query(Delivery).filter(Delivery.rule_id == "rule-limit-test").count() == 12
    assert session.query(InboxItem).count() == inbox_count


def test_disabled_rule_cancels_pending_and_stops_future_delivery(analyst, session):
    _add_rule(session, "rule-unsub-test", {"field": "score", "op": "gte", "value": 0}, quiet={"from": "22:00", "to": "08:00"}, daily_limit=100)
    evening = "2026-12-30T15:00:00+00:00"
    first = analyst.post("/api/v1/rules/rule-unsub-test/evaluate", json={"now": evening})
    assert first.status_code == 200
    assert first.json()["data"]["scheduled"] == 16
    session.expire_all()
    scheduled = session.scalars(select(Delivery).where(Delivery.rule_id == "rule-unsub-test", Delivery.state == "scheduled")).all()
    assert len(scheduled) == 4
    inbox_before = session.query(InboxItem).count()

    disabled = analyst.patch("/api/v1/rules/rule-unsub-test", json={"enabled": False})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["data"]["enabled"] is False
    session.expire_all()
    assert all(session.get(Delivery, d.id).state == "cancelled" for d in scheduled)

    morning = "2026-12-31T00:00:00+00:00"
    after = analyst.post("/api/v1/rules/rule-unsub-test/evaluate", json={"now": morning})
    assert after.status_code == 200
    data = after.json()["data"]
    assert data["skipped"] is True and data["skipReason"] == "rule_disabled"
    assert data["scheduled"] == 0 and data["delivered"] == 0 and data["deliveryIds"] == []
    session.expire_all()
    assert session.query(InboxItem).count() == inbox_before
    assert session.query(Delivery).filter(Delivery.rule_id == "rule-unsub-test", Delivery.state == "scheduled").count() == 0
