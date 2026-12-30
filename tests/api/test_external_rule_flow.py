from __future__ import annotations

import json
import socket
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import db as db_module
from app.config import reset_settings_cache
from app.models import AppSetting, AuditLog, Channel, Delivery, DeliveryReceipt, InboxItem, Rule, User
from app.services import channel_adapters

API = "/api/v1"


@pytest.fixture()
def db_session(backend):
    session = db_module.SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def outbound_enabled(db_session, monkeypatch):
    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "1")
    monkeypatch.setenv("FSR_ALLOWED_OUTBOUND_HOSTS", "example.test")
    reset_settings_cache()
    row = db_session.scalar(select(AppSetting).where(AppSetting.key == "outbound"))
    if row is None:
        row = AppSetting(key="outbound", value={"externalDeliveryEnabled": True})
        db_session.add(row)
    else:
        row.value = {"externalDeliveryEnabled": True}
    db_session.commit()
    return db_session


def _create_channel(admin, name: str = "外部规则测试渠道") -> str:
    response = admin.post(
        f"{API}/admin/channels",
        json={
            "kind": "webhook",
            "name": name,
            "scopeId": "company",
            "config": {"webhookUrl": "env:RULE_FLOW_WEBHOOK_URL", "secretRef": "env:RULE_FLOW_WEBHOOK_SECRET"},
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["enabled"] is False and data["approved"] is False
    assert "RULE_FLOW_WEBHOOK_URL" not in response.text
    assert "RULE_FLOW_WEBHOOK_SECRET" not in response.text
    return data["id"]


def _approve_and_enable(admin, channel_id: str) -> None:
    approved = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": True})
    assert approved.status_code == 200, approved.text
    enabled = admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    data = enabled.json()["data"]
    assert data["approved"] is True and data["enabled"] is True


def _create_external_rule(
    admin,
    channel_id: str,
    *,
    name: str = "云舟外部推送",
    keyword: str = "云舟",
    quiet: dict | None = None,
    daily_limit: int = 10,
) -> str:
    response = admin.post(
        f"{API}/rules",
        json={
            "name": name,
            "scopeId": "company",
            "mode": "event",
            "predicate": {"field": "keyword", "op": "contains", "value": keyword},
            "destinations": [{"kind": "webhook", "channelId": channel_id}],
            "timezone": "Asia/Shanghai",
            "quiet": quiet or {},
            "dailyLimit": daily_limit,
            "enabled": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


def _install_fake_transport(monkeypatch, *, response: dict | None = None):
    calls = []
    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "hooks.example.test" or str(host).endswith(".example.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 443)))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    def fake_post(url, payload, *, headers=None, timeout=10.0):
        calls.append({"url": url, "payload": payload, "headers": headers})
        body = json.dumps(response if response is not None else {"code": 0}).encode("utf-8")
        return channel_adapters.HttpResult(200, body)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(channel_adapters, "_post_json", fake_post)
    return calls


def test_channel_patch_lifecycle_permissions_and_audit(admin, employee, db_session):
    secret_url = "https://hooks.example.test/hook/PATCH-SECRET-URL"
    credential_ref = "env:PATCH-SECRET-CREDENTIAL-REF"
    created = admin.post(
        f"{API}/admin/channels",
        json={
            "kind": "webhook",
            "name": "审批生命周期测试",
            "scopeId": "company",
            "config": {"webhookUrl": secret_url, "note": "保留字段"},
            "credentialRef": credential_ref,
        },
    )
    assert created.status_code == 201, created.text
    channel_id = created.json()["data"]["id"]
    assert secret_url not in created.text and credential_ref not in created.text
    assert created.json()["data"]["config"]["webhookUrl"] == "[redacted]"

    denied = employee.patch(f"{API}/admin/channels/{channel_id}", json={"approved": True})
    assert denied.status_code == 403

    empty = admin.patch(f"{API}/admin/channels/{channel_id}", json={})
    assert empty.status_code == 422

    before_approval = admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": True})
    assert before_approval.status_code == 409
    assert before_approval.json()["error"]["code"] == "CHANNEL_NOT_APPROVED"

    approved = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": True})
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["approved"] is True
    assert approved.json()["data"]["enabled"] is False

    enabled = admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["data"]["enabled"] is True

    revoked = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": False})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["data"]["approved"] is False
    assert revoked.json()["data"]["enabled"] is False

    in_app = admin.post(
        f"{API}/admin/channels",
        json={"kind": "in_app", "name": "站内审批校验", "scopeId": "company"},
    )
    assert in_app.status_code == 201, in_app.text
    in_app_approve = admin.patch(
        f"{API}/admin/channels/{in_app.json()['data']['id']}", json={"approved": False}
    )
    assert in_app_approve.status_code == 422

    db_session.expire_all()
    row = db_session.get(Channel, channel_id)
    assert row is not None and row.approved is False and row.enabled is False
    audits = db_session.scalars(select(AuditLog).where(AuditLog.action == "admin.channel.update")).all()
    assert len(audits) >= 3
    audit_text = json.dumps([audit.diff for audit in audits], ensure_ascii=False)
    assert secret_url not in audit_text
    assert credential_ref not in audit_text
    listing = admin.get(f"{API}/admin/channels")
    assert listing.status_code == 200
    assert secret_url not in listing.text and credential_ref not in listing.text


def test_rule_channels_lists_only_approved_enabled_and_readable(admin, employee, eng, outbound_enabled):
    db = outbound_enabled
    channel_id = _create_channel(admin, name="规则渠道下拉测试")

    def listing(client):
        response = client.get(f"{API}/channels")
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        return response, data, {item["id"]: item for item in data["items"]}

    response, data, items = listing(admin)
    assert channel_id not in items
    assert "RULE_FLOW_WEBHOOK_URL" not in response.text and "RULE_FLOW_WEBHOOK_SECRET" not in response.text
    assert data["externalDeliveryEnabled"] is True

    assert admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": True}).status_code == 200
    _, _, items = listing(admin)
    assert channel_id not in items, "approved but disabled channels must not be selectable"

    assert admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": True}).status_code == 200
    response, _, items = listing(admin)
    assert channel_id in items
    item = items[channel_id]
    assert item == {
        "id": channel_id,
        "kind": "webhook",
        "name": "规则渠道下拉测试",
        "scopeId": "company",
        "external": True,
    }
    assert "RULE_FLOW_WEBHOOK_URL" not in response.text and "RULE_FLOW_WEBHOOK_SECRET" not in response.text

    _, _, employee_items = listing(employee)
    assert channel_id in employee_items

    restricted = admin.post(
        f"{API}/admin/channels",
        json={"kind": "in_app", "name": "工程受限渠道", "scopeId": "project-eng-secret"},
    )
    assert restricted.status_code == 201, restricted.text
    restricted_id = restricted.json()["data"]["id"]
    _, _, admin_items = listing(admin)
    assert restricted_id not in admin_items
    _, _, eng_items = listing(eng)
    assert restricted_id in eng_items
    assert all(set(entry) == {"id", "kind", "name", "scopeId", "external"} for entry in eng_items.values())


def test_external_rule_evaluation_queues_and_worker_delivers(admin, outbound_enabled, monkeypatch):
    db = outbound_enabled
    secret_url = "https://hooks.example.test/hook/rule-flow"
    monkeypatch.setenv("RULE_FLOW_WEBHOOK_URL", secret_url)
    calls = _install_fake_transport(monkeypatch, response={"code": 0})

    channel_id = _create_channel(admin)
    _approve_and_enable(admin, channel_id)
    rule_id = _create_external_rule(admin, channel_id)

    now = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
    evaluated = admin.post(f"{API}/rules/{rule_id}/evaluate", json={"now": now.isoformat()})
    assert evaluated.status_code == 200, evaluated.text
    summary = evaluated.json()["data"]
    assert summary["matched"] >= 3, summary
    assert summary["externalSkipped"] == 0
    assert summary["externalScheduled"] >= 3
    assert summary["delivered"] == 0
    assert summary["inboxCreated"] == 0

    db.expire_all()
    owner = db.scalar(select(User).where(User.email == "admin@frontier.local"))
    rows = db.scalars(select(Delivery).where(Delivery.rule_id == rule_id)).all()
    assert len(rows) == summary["externalScheduled"] >= 3
    assert all(row.state == "pending" and row.channel_id == channel_id for row in rows)
    assert all(row.recipient_user_id == owner.id for row in rows)
    assert all(row.kind == "alert" for row in rows)
    delivery_ids = {row.id for row in rows}
    assert not db.scalars(select(InboxItem).where(InboxItem.delivery_id.in_(delivery_ids))).all()

    # Re-evaluating the same revision dedupes and does not queue a second send.
    repeated = admin.post(f"{API}/rules/{rule_id}/evaluate", json={"now": now.isoformat()})
    assert repeated.status_code == 200, repeated.text
    repeated_summary = repeated.json()["data"]
    assert repeated_summary["externalScheduled"] == 0
    assert repeated_summary["deduplicated"] >= len(delivery_ids)

    from workers.jobs import deliver_pending

    result = deliver_pending(limit=100, now=now + timedelta(seconds=5))
    assert result["status"] == "ok"
    assert result["failed"] == 0 and result["dead"] == 0 and result["unknown"] == 0
    assert result["delivered"] >= len(delivery_ids)
    assert len(calls) >= len(delivery_ids)

    db.expire_all()
    delivered = db.scalars(select(Delivery).where(Delivery.rule_id == rule_id)).all()
    assert all(row.state == "delivered" and row.last_error is None for row in delivered)
    assert all(row.attempt_count == 1 for row in delivered)
    receipts = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id.in_(delivery_ids))).all()
    assert len(receipts) == len(delivery_ids)
    assert all(receipt.state == "delivered" and receipt.receipt.get("channel") == "webhook" for receipt in receipts)
    assert all(secret_url not in json.dumps(receipt.receipt, ensure_ascii=False) for receipt in receipts)
    assert secret_url not in evaluated.text and secret_url not in repeated.text

    sent_payload = calls[0]["payload"]
    assert sent_payload.get("title")
    assert sent_payload.get("deliveryId") in delivery_ids


def test_external_rule_skips_unapproved_or_disabled_channel(admin, outbound_enabled, db_session):
    outbound_enabled
    channel_id = _create_channel(admin, name="未审批跳过测试")
    _approve_and_enable(admin, channel_id)
    rule_id = _create_external_rule(admin, channel_id, name="审批撤销后跳过")

    revoked = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": False})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["data"]["enabled"] is False

    evaluated = admin.post(f"{API}/rules/{rule_id}/evaluate", json={"now": "2026-12-30T06:00:00+00:00"})
    assert evaluated.status_code == 200, evaluated.text
    summary = evaluated.json()["data"]
    assert summary["externalSkipped"] >= 1
    assert summary["externalScheduled"] == 0
    assert summary["delivered"] == 0
    db_session.expire_all()
    assert not db_session.scalars(select(Delivery).where(Delivery.rule_id == rule_id)).all()

    # Re-approving is required before enabling again; a stale enabled flag can never bypass approval.
    reapprove = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": True})
    assert reapprove.status_code == 200
    stale = admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": True})
    assert stale.status_code == 200 and stale.json()["data"]["enabled"] is True
    disabled = admin.patch(f"{API}/admin/channels/{channel_id}", json={"enabled": False})
    assert disabled.status_code == 200 and disabled.json()["data"]["approved"] is True

    evaluated_again = admin.post(f"{API}/rules/{rule_id}/evaluate", json={"now": "2026-12-30T06:00:00+00:00"})
    assert evaluated_again.status_code == 200, evaluated_again.text
    again = evaluated_again.json()["data"]
    assert again["externalSkipped"] >= 1 and again["externalScheduled"] == 0
    db_session.expire_all()
    assert not db_session.scalars(select(Delivery).where(Delivery.rule_id == rule_id)).all()


def test_external_failed_delivery_retry_requeues_for_worker(admin, outbound_enabled, monkeypatch):
    db = outbound_enabled
    secret_url = "https://hooks.example.test/hook/retry-flow"
    monkeypatch.setenv("RULE_FLOW_WEBHOOK_URL", secret_url)
    calls = _install_fake_transport(monkeypatch, response={"code": 0})

    channel_id = _create_channel(admin, name="外部失败重试渠道")
    _approve_and_enable(admin, channel_id)
    rule_id = _create_external_rule(admin, channel_id, name="单事件外部重试", keyword="下调")
    evaluated = admin.post(f"{API}/rules/{rule_id}/evaluate", json={"now": "2026-12-30T06:00:00+00:00"})
    assert evaluated.status_code == 200, evaluated.text
    assert evaluated.json()["data"]["externalScheduled"] == 1

    db.expire_all()
    row = db.scalar(select(Delivery).where(Delivery.rule_id == rule_id))
    assert row is not None and row.state == "pending"
    delivery_id = row.id
    row.state = "failed"
    row.last_error = "webhook_http_503"
    row.attempt_count = 1
    row.next_attempt_at = None
    db.commit()

    retried = admin.post(f"{API}/deliveries/{delivery_id}/retry", json={})
    assert retried.status_code == 200, retried.text
    data = retried.json()["data"]
    assert data["state"] == "pending"
    assert data["attemptCount"] == 1, "queueing an external retry must not count as a send attempt"
    newest = data["receipts"][-1]
    assert newest["state"] == "pending"
    assert newest["receipt"]["queued"] is True
    assert newest["receipt"]["channel"] == "webhook"
    assert "mock" not in newest["receipt"]
    assert "本地环境不发起真实外部请求" not in retried.text and "mock" not in retried.text.lower()

    audits = db.scalars(select(AuditLog).where(AuditLog.action == "delivery.retry")).all()
    assert len(audits) >= 1
    audit_diff = audits[-1].diff
    assert audit_diff["queued"] is True and audit_diff["mock"] is False
    assert audit_diff["state"] == "pending"

    while_pending = admin.post(f"{API}/deliveries/{delivery_id}/retry", json={})
    assert while_pending.status_code == 409
    assert while_pending.json()["error"]["code"] == "INVALID_DELIVERY_STATE"

    from workers.jobs import deliver_pending

    result = deliver_pending(limit=100, now=datetime.now(timezone.utc) + timedelta(seconds=30))
    assert result["delivered"] >= 1 and result["failed"] == 0, result
    assert len(calls) == 1
    assert calls[0]["url"] == secret_url

    db.expire_all()
    delivered = db.get(Delivery, delivery_id)
    assert delivered.state == "delivered" and delivered.last_error is None
    assert delivered.attempt_count == 2
    receipts = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == delivery_id)).all()
    assert receipts[-1].state == "delivered" and receipts[-1].receipt["channel"] == "webhook"

    delivered.state = "failed"
    delivered.last_error = "manual_failure_for_gate_test"
    delivered.next_attempt_at = None
    db.commit()
    revoked = admin.patch(f"{API}/admin/channels/{channel_id}", json={"approved": False})
    assert revoked.status_code == 200
    denied = admin.post(f"{API}/deliveries/{delivery_id}/retry", json={})
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "CHANNEL_NOT_APPROVED"
    db.expire_all()
    assert db.get(Delivery, delivery_id).state == "failed"


def test_external_rule_quiet_hours_and_daily_limit_schedule(admin, outbound_enabled, db_session):
    outbound_enabled
    channel_id = _create_channel(admin, name="静默限额测试")
    _approve_and_enable(admin, channel_id)

    quiet_rule_id = _create_external_rule(
        admin, channel_id, name="静默时段外部规则", quiet={"from": "22:00", "to": "08:00"}, daily_limit=10
    )
    quiet_now = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)  # 23:00 Asia/Shanghai
    quiet_eval = admin.post(f"{API}/rules/{quiet_rule_id}/evaluate", json={"now": quiet_now.isoformat()})
    assert quiet_eval.status_code == 200, quiet_eval.text
    quiet_summary = quiet_eval.json()["data"]
    assert quiet_summary["externalScheduled"] >= 3
    assert quiet_summary["externalSkipped"] == 0
    assert quiet_summary["deferred"] >= 3 and quiet_summary["scheduled"] >= 3
    assert quiet_summary["delivered"] == 0

    db_session.expire_all()
    quiet_rows = db_session.scalars(select(Delivery).where(Delivery.rule_id == quiet_rule_id)).all()
    assert len(quiet_rows) == quiet_summary["externalScheduled"]
    assert all(row.channel_id == channel_id and row.state == "scheduled" and row.kind == "alert" for row in quiet_rows)
    expected_resume = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)  # 08:00 Asia/Shanghai
    assert all(row.scheduled_for is not None for row in quiet_rows)
    for row in quiet_rows:
        scheduled_for = row.scheduled_for
        if scheduled_for.tzinfo is None:
            scheduled_for = scheduled_for.replace(tzinfo=timezone.utc)
        assert scheduled_for == expected_resume

    limit_channel_id = _create_channel(admin, name="限额独立渠道")
    _approve_and_enable(admin, limit_channel_id)
    limit_rule_id = _create_external_rule(admin, limit_channel_id, name="每日限额外部规则", quiet={}, daily_limit=1)
    limit_now = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
    limit_eval = admin.post(f"{API}/rules/{limit_rule_id}/evaluate", json={"now": limit_now.isoformat()})
    assert limit_eval.status_code == 200, limit_eval.text
    limit_summary = limit_eval.json()["data"]
    assert limit_summary["externalScheduled"] >= 3, limit_summary
    assert limit_summary["immediate"] == 1
    assert limit_summary["scheduled"] >= 2
    assert limit_summary["delivered"] == 0

    db_session.expire_all()
    limit_rows = db_session.scalars(select(Delivery).where(Delivery.rule_id == limit_rule_id)).all()
    assert len(limit_rows) == limit_summary["externalScheduled"]
    pending_rows = [row for row in limit_rows if row.state == "pending"]
    scheduled_rows = [row for row in limit_rows if row.state == "scheduled"]
    assert len(pending_rows) == 1 and len(scheduled_rows) == len(limit_rows) - 1 >= 2
    assert all(row.channel_id == limit_channel_id and row.kind == "alert" for row in limit_rows)
    for row in scheduled_rows:
        scheduled_for = row.scheduled_for
        if scheduled_for.tzinfo is None:
            scheduled_for = scheduled_for.replace(tzinfo=timezone.utc)
        assert scheduled_for > limit_now
