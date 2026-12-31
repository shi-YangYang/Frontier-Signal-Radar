from __future__ import annotations

import base64
import hashlib
import hmac
import json
import socket
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx
import pytest
from sqlalchemy import select

from app import db as db_module
from app.config import reset_settings_cache
from app.db import utcnow
from app.models import AppSetting, AuditLog, Channel, Delivery, DeliveryReceipt
from app.services import channel_adapters


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(backend):
    session = db_module.SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def external_enabled(db_session, monkeypatch):
    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "1")
    reset_settings_cache()
    row = db_session.scalar(select(AppSetting).where(AppSetting.key == "outbound"))
    if row is None:
        row = AppSetting(key="outbound", value={"externalDeliveryEnabled": True})
        db_session.add(row)
    else:
        row.value = {"externalDeliveryEnabled": True}
    db_session.commit()
    return db_session


@pytest.fixture()
def outbound_allowed(monkeypatch):
    monkeypatch.setenv("FSR_ALLOWED_OUTBOUND_HOSTS", "example.test")
    reset_settings_cache()
    real_getaddrinfo = socket.getaddrinfo
    state = {"ip": "93.184.216.34", "fail": False}

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "example.test" or str(host).endswith(".example.test"):
            if state["fail"]:
                raise socket.gaierror("fake dns failure")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (state["ip"], int(port or 443)))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    return state


def _make_channel(
    db,
    *,
    kind="feishu",
    config=None,
    credential_ref=None,
    enabled=True,
    approved=True,
    name="测试渠道",
):
    channel = Channel(
        id=f"chn-test-{uuid.uuid4().hex[:10]}",
        kind=kind,
        name=name,
        scope_id="team-product",
        config=config if config is not None else {},
        credential_ref=credential_ref,
        enabled=enabled,
        approved=approved,
    )
    db.add(channel)
    db.commit()
    return channel


def _msg(**overrides):
    message = {
        "title": "测试标题",
        "text": "正文内容",
        "author": "作者",
        "url": "https://example.com/item",
        "postedAt": "2026-12-30T00:00:00+00:00",
        "source": "Frontier Signal Radar",
    }
    message.update(overrides)
    return message


def _install_post(monkeypatch, *, response=None, error=None):
    calls = []

    def fake_post(url, payload, *, headers=None, timeout=10.0):
        calls.append({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        if error is not None:
            raise error
        if isinstance(response, channel_adapters.HttpResult):
            return response
        body = json.dumps(response if response is not None else {"code": 0}).encode("utf-8")
        return channel_adapters.HttpResult(200, body)

    monkeypatch.setattr(channel_adapters, "_post_json", fake_post)
    return calls


def _install_request(monkeypatch, *, response=None, error=None):
    calls = []

    def fake_request(method, url, *, json_body=None, headers=None, timeout=10.0):
        calls.append({
            "method": method, "url": url, "json_body": json_body,
            "headers": headers, "timeout": timeout,
        })
        if error is not None:
            raise error
        if isinstance(response, channel_adapters.HttpResult):
            return response
        body = json.dumps(response if response is not None else {"code": 0}).encode("utf-8")
        return channel_adapters.HttpResult(200, body)

    monkeypatch.setattr(channel_adapters, "_request", fake_request)
    return calls


def _aware(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _make_delivery(db, channel, *, key=None, state="pending", kind="alert", payload=None, created_at=None, scheduled_for=None):
    moment = created_at or utcnow()
    delivery = Delivery(
        delivery_key=key or f"test-{uuid.uuid4().hex}",
        channel_id=channel.id,
        recipient_user_id="usr_analyst",
        event_id="evt-1",
        event_revision_id="evr-1",
        event_rev=1,
        mode="event",
        kind=kind,
        state=state,
        payload=payload if payload is not None else {"title": "内部标题-SECRET", "summary": "内部摘要-SECRET"},
        created_at=moment,
        updated_at=moment,
        scheduled_for=scheduled_for,
    )
    db.add(delivery)
    db.commit()
    return delivery


# ---------------------------------------------------------------------------
# Adapter payloads and business codes
# ---------------------------------------------------------------------------


def test_feishu_payload_and_business_codes(external_enabled, outbound_allowed, monkeypatch, caplog):
    db = external_enabled
    token = "FEISHU-SECRET-TOKEN-123"
    channel = _make_channel(db, kind="feishu", config={"webhookUrl": f"https://hooks.example.test/feishu/{token}"})
    calls = _install_post(monkeypatch, response={"code": 0, "msg": "success"})

    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "delivered"
    assert result.provider_code == "0"
    assert result.http_status == 200
    assert result.retryable is False
    assert calls[0]["url"] == f"https://hooks.example.test/feishu/{token}"
    assert calls[0]["timeout"] == 10.0
    assert calls[0]["payload"]["msg_type"] == "text"
    text = calls[0]["payload"]["content"]["text"]
    assert "测试标题" in text and "正文内容" in text and "https://example.com/item" in text and "作者" in text
    assert result.receipt["channel"] == "feishu" and result.receipt["delivered"] is True
    assert token not in json.dumps(result.to_dict(), ensure_ascii=False)

    # Feishu also returns StatusCode in webhook responses.
    _install_post(monkeypatch, response={"StatusCode": 0, "StatusMessage": "success"})
    status_code_result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert status_code_result.status == "delivered" and status_code_result.provider_code == "0"

    # Non-zero business codes are permanent failures; provider messages are not echoed.
    caplog.set_level("INFO")
    _install_post(monkeypatch, response={"code": 19021, "msg": f"sign match fail {token}"})
    failed = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert failed.status == "failed"
    assert failed.provider_code == "19021"
    assert failed.retryable is False
    assert failed.receipt.get("businessError") is True
    serialized = json.dumps(failed.to_dict(), ensure_ascii=False)
    assert token not in serialized and "sign match fail" not in serialized
    assert token not in caplog.text

    # 2xx with unparsable body is ambiguous, not a fake success.
    _install_post(monkeypatch, response=channel_adapters.HttpResult(200, b"<html>not json</html>"))
    unknown = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert unknown.status == "unknown" and unknown.provider_code == "invalid_response"
    assert unknown.receipt.get("uncertain") is True


def test_wecom_markdown_payload_and_business_error(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    channel = _make_channel(db, kind="wecom", config={"webhook": "https://hooks.example.test/wecom/key-WECOM-1"})
    calls = _install_post(monkeypatch, response={"errcode": 0, "errmsg": "ok"})
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "delivered" and result.provider_code == "0"
    assert calls[0]["payload"]["msgtype"] == "markdown"
    content = calls[0]["payload"]["markdown"]["content"]
    assert "测试标题" in content and "正文内容" in content and "[查看详情]" in content

    _install_post(monkeypatch, response={"errcode": 93000, "errmsg": "invalid webhook key-WECOM-1"})
    failed = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert failed.status == "failed" and failed.retryable is False
    assert failed.provider_code == "93000"
    assert "key-WECOM-1" not in json.dumps(failed.to_dict(), ensure_ascii=False)


def test_dingtalk_signature_payload_and_secret_references(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    secret = "SECtest123"
    timestamp = "1700000000000"
    expected_sign = "w3RMHXzixTMdzr8OHJUmVLS4IoPJVdu%2BUt1LE48MePE%3D"
    assert channel_adapters.dingtalk_sign(secret, timestamp) == expected_sign
    raw = base64.b64encode(
        hmac.new(secret.encode("utf-8"), f"{timestamp}\n{secret}".encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    assert quote_plus(raw) == expected_sign
    monkeypatch.setattr(channel_adapters.time, "time", lambda: 1700000000.0)

    channel = _make_channel(
        db, kind="dingtalk",
        config={"webhookUrl": "https://hooks.example.test/dingtalk?access_token=tok-123", "secret": secret},
    )
    calls = _install_post(monkeypatch, response={"errcode": 0, "errmsg": "ok"})
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "delivered" and result.provider_code == "0"
    query = parse_qs(urlparse(calls[0]["url"]).query)
    assert query["access_token"] == ["tok-123"]
    assert query["timestamp"] == [timestamp]
    # parse_qs decodes the single URL-encoding of the query value.
    assert query["sign"] == [raw]
    assert f"sign={expected_sign}" in calls[0]["url"]
    payload = calls[0]["payload"]
    assert payload["msgtype"] == "markdown"
    assert payload["markdown"]["title"] == "测试标题"
    assert "正文内容" in payload["markdown"]["text"]
    assert payload["timestamp"] == timestamp and payload["sign"] == expected_sign
    assert secret not in calls[0]["url"]
    assert secret not in json.dumps(result.to_dict(), ensure_ascii=False)

    # Top-level credential_ref can be used as the signing-secret reference.
    monkeypatch.setenv("DINGTALK_SIGN_SECRET", "env-secret-value")
    cred_channel = _make_channel(
        db, kind="dingtalk",
        config={"webhookUrl": "https://hooks.example.test/dingtalk2"},
        credential_ref="env:DINGTALK_SIGN_SECRET",
    )
    calls = _install_post(monkeypatch, response={"errcode": 0, "errmsg": "ok"})
    result = channel_adapters.send_external_channel(cred_channel, _msg(), db=db)
    assert result.status == "delivered"
    query = parse_qs(urlparse(calls[0]["url"]).query)
    env_raw = base64.b64encode(
        hmac.new(b"env-secret-value", f"{timestamp}\nenv-secret-value".encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    expected_env_sign = quote_plus(env_raw)
    assert query["sign"] == [env_raw]
    assert f"sign={expected_env_sign}" in calls[0]["url"]
    assert "env-secret-value" not in json.dumps(result.to_dict(), ensure_ascii=False)
    assert "env-secret-value" not in calls[0]["url"]

    # Missing signing secret is a configuration error before any network call.
    no_secret = _make_channel(db, kind="dingtalk", config={"webhookUrl": "https://hooks.example.test/dingtalk3"})
    calls = _install_post(monkeypatch, response={"errcode": 0})
    result = channel_adapters.send_external_channel(no_secret, _msg(), db=db)
    assert result.status == "failed" and result.provider_code == "missing_secret"
    assert result.receipt.get("configError") is True and calls == []


def test_bark_post_get_and_business_code(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    channel = _make_channel(db, kind="bark", config={"url": "https://api.example.test/push/BARK-KEY-1"})
    calls = _install_post(monkeypatch, response={"code": 200, "message": "success"})
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "delivered" and result.provider_code == "200"
    assert calls[0]["payload"]["title"] == "测试标题"
    assert "正文内容" in calls[0]["payload"]["body"]
    assert calls[0]["payload"]["url"] == "https://example.com/item"

    get_channel = _make_channel(
        db, kind="bark",
        config={"url": "https://api.example.test/push/BARK-KEY-2", "method": "GET"},
    )
    get_calls = _install_request(monkeypatch, response={"code": 200})
    result = channel_adapters.send_external_channel(get_channel, _msg(), db=db)
    assert result.status == "delivered"
    assert get_calls[0]["method"] == "GET"
    query = parse_qs(urlparse(get_calls[0]["url"]).query)
    assert query["title"] == ["测试标题"]
    assert "正文内容" in query["body"][0]

    _install_post(monkeypatch, response={"code": 400, "message": "failed"})
    failed = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert failed.status == "failed" and failed.retryable is False and failed.provider_code == "400"


def test_generic_webhook_payload_and_2xx_success(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    channel = _make_channel(db, kind="webhook", config={"webhook": "https://hooks.example.test/generic?token=GEN-TOKEN"})
    calls = _install_post(monkeypatch, response=channel_adapters.HttpResult(204, b""))
    message = _msg(kind="alert", eventId="evt-1", deliveryId="dlv-1", ignored="do-not-forward")
    result = channel_adapters.send_external_channel(channel, message, db=db)
    assert result.status == "delivered" and result.provider_code == "http_204"
    payload = calls[0]["payload"]
    for key in ("title", "author", "url", "text", "postedAt", "source"):
        assert key in payload
    assert payload["title"] == "测试标题" and payload["text"] == "正文内容"
    assert payload["eventId"] == "evt-1" and payload["kind"] == "alert"
    assert "ignored" not in payload
    assert "GEN-TOKEN" not in json.dumps(result.to_dict(), ensure_ascii=False)

    # "通用 Webhook" kind alias is accepted.
    alias_channel = _make_channel(db, kind="通用 Webhook", config={"url": "https://hooks.example.test/generic2"})
    _install_post(monkeypatch, response=channel_adapters.HttpResult(200, b""))
    assert channel_adapters.send_external_channel(alias_channel, _msg(), db=db).status == "delivered"


# ---------------------------------------------------------------------------
# HTTP failure classification and unknown results
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_http_retryable_statuses(external_enabled, outbound_allowed, monkeypatch, status):
    db = external_enabled
    channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/hook/HOOK-SECRET-XYZ"})
    _install_post(monkeypatch, response=channel_adapters.HttpResult(status, b""))
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "retry_wait" and result.retryable is True
    assert result.http_status == status and result.provider_code == f"http_{status}"
    assert "HOOK-SECRET-XYZ" not in json.dumps(result.to_dict(), ensure_ascii=False)


@pytest.mark.parametrize("status", [400, 401, 403])
def test_http_permanent_4xx_statuses(external_enabled, outbound_allowed, monkeypatch, status):
    db = external_enabled
    channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/hook/HOOK-SECRET-XYZ"})
    _install_post(monkeypatch, response=channel_adapters.HttpResult(status, b'{"error":"token HOOK-SECRET-XYZ"}'))
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "failed" and result.retryable is False
    assert result.http_status == status and result.provider_code == f"http_{status}"
    assert "HOOK-SECRET-XYZ" not in json.dumps(result.to_dict(), ensure_ascii=False)


def test_http_5xx_redirect_and_transport_failures_are_unknown(external_enabled, outbound_allowed, monkeypatch, caplog):
    db = external_enabled
    token = "HOOK-SECRET-XYZ"
    channel = _make_channel(db, kind="webhook", config={"webhookUrl": f"https://hooks.example.test/hook/{token}"})

    _install_post(monkeypatch, response=channel_adapters.HttpResult(500, b""))
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "unknown" and result.retryable is False
    assert result.receipt.get("uncertain") is True

    _install_post(monkeypatch, response=channel_adapters.HttpResult(302, b"", ))
    redirect = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert redirect.status == "failed" and redirect.retryable is False
    assert redirect.provider_code == "redirect_not_allowed"

    coded_channel = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/large"})
    _install_post(monkeypatch, response=channel_adapters.HttpResult(200, b"{}", too_large=True))
    too_large = channel_adapters.send_external_channel(coded_channel, _msg(), db=db)
    assert too_large.status == "unknown" and too_large.provider_code == "invalid_response"

    caplog.set_level("INFO")
    _install_post(monkeypatch, error=httpx.ReadTimeout(f"timeout {token} https://hooks.example.test/hook/{token}"))
    timeout = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert timeout.status == "unknown" and timeout.retryable is False and timeout.provider_code == "timeout"
    serialized = json.dumps(timeout.to_dict(), ensure_ascii=False)
    assert token not in serialized and "timeout " not in serialized and "hooks.example.test" not in serialized
    assert token not in caplog.text

    _install_post(monkeypatch, error=httpx.ConnectError(f"reset {token}"))
    reset = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert reset.status == "unknown" and reset.provider_code == "transport_error"

    _install_post(monkeypatch, error=RuntimeError(f"unexpected {token}"))
    unexpected = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert unexpected.status == "unknown" and unexpected.provider_code == "adapter_error"
    assert token not in json.dumps(unexpected.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# SMTP email
# ---------------------------------------------------------------------------


def test_email_smtp_payload_and_credential_refs(external_enabled, outbound_allowed, monkeypatch, caplog):
    db = external_enabled
    monkeypatch.setenv("SMTP_TEST_USER", "smtp-user")
    monkeypatch.setenv("SMTP_TEST_PASS", "smtp-pass-super-secret")
    channel = _make_channel(db, kind="email", config={
        "smtpHost": "smtp.example.test",
        "smtpPort": 465,
        "smtpUserRef": "env:SMTP_TEST_USER",
        "smtpPassRef": "env:SMTP_TEST_PASS",
        "from": "radar@example.test",
        "to": "first@example.test; second@example.test",
        "useSsl": True,
        "startTls": False,
    })
    captured = []

    def fake_smtp(**kwargs):
        captured.append(kwargs)
        return "<msg-1@example.test>"

    monkeypatch.setattr(channel_adapters, "_send_smtp", fake_smtp)
    caplog.set_level("INFO")
    result = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert result.status == "delivered" and result.provider_code == "smtp_accepted"
    assert result.http_status is None and result.retryable is False
    assert len(captured) == 1
    call = captured[0]
    assert call["host"] == "smtp.example.test" and call["port"] == 465
    assert call["use_ssl"] is True and call["start_tls"] is False
    assert call["username"] == "smtp-user" and call["password"] == "smtp-pass-super-secret"
    assert call["from_addr"] == "radar@example.test"
    assert call["to_addrs"] == ["first@example.test", "second@example.test"]
    assert "测试标题" in call["subject"] and "正文内容" in call["body"]
    assert result.receipt["messageId"] == "<msg-1@example.test>"
    assert result.receipt["recipientCount"] == 2
    serialized = json.dumps(result.to_dict(), ensure_ascii=False)
    for secret in ("smtp-pass-super-secret", "smtp-user", "smtp.example.test"):
        assert secret not in serialized
    assert "smtp-pass-super-secret" not in caplog.text

    # Missing referenced password -> explicit configuration error, no SMTP call.
    monkeypatch.delenv("SMTP_TEST_PASS")
    captured.clear()
    missing = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert missing.status == "failed" and missing.provider_code == "credential_unavailable"
    assert missing.receipt.get("configError") is True and captured == []
    assert "SMTP_TEST_PASS" not in json.dumps(missing.to_dict(), ensure_ascii=False)

    # Missing password reference entirely -> explicit configuration error.
    no_pass = _make_channel(db, kind="email", config={
        "smtpHost": "smtp.example.test", "smtpPort": 465, "smtpUserRef": "env:SMTP_TEST_USER",
        "from": "radar@example.test", "to": "one@example.test", "useSsl": True,
    })
    missing_pass = channel_adapters.send_external_channel(no_pass, _msg(), db=db)
    assert missing_pass.status == "failed" and missing_pass.provider_code == "missing_email_credentials"
    assert captured == []


def test_email_smtp_failure_classification(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    monkeypatch.setenv("SMTP_TEST_USER", "smtp-user")
    monkeypatch.setenv("SMTP_TEST_PASS", "smtp-pass")
    channel = _make_channel(db, kind="email", config={
        "smtpHost": "smtp.example.test", "smtpPort": 587,
        "smtpUserRef": "env:SMTP_TEST_USER", "smtpPassRef": "env:SMTP_TEST_PASS",
        "from": "radar@example.test", "to": ["one@example.test"], "startTls": True,
    })

    def raise_error(error):
        def fake_smtp(**kwargs):
            raise error
        return fake_smtp

    monkeypatch.setattr(channel_adapters, "_send_smtp", raise_error(smtplib.SMTPAuthenticationError(535, b"bad auth")))
    auth_failed = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert auth_failed.status == "failed" and auth_failed.retryable is False
    assert auth_failed.provider_code == "smtp_auth_failed"

    monkeypatch.setattr(channel_adapters, "_send_smtp", raise_error(smtplib.SMTPResponseException(421, b"try later")))
    temporary = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert temporary.status == "retry_wait" and temporary.retryable is True
    assert temporary.provider_code == "smtp_temporary_failure"

    monkeypatch.setattr(channel_adapters, "_send_smtp", raise_error(smtplib.SMTPResponseException(550, b"rejected")))
    permanent = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert permanent.status == "failed" and permanent.retryable is False
    assert permanent.provider_code == "smtp_permanent_failure"

    monkeypatch.setattr(channel_adapters, "_send_smtp", raise_error(smtplib.SMTPServerDisconnected("connection reset")))
    uncertain = channel_adapters.send_external_channel(channel, _msg(), db=db)
    assert uncertain.status == "unknown" and uncertain.retryable is False
    assert uncertain.provider_code == "smtp_connection_error"
    assert "connection reset" not in json.dumps(uncertain.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Gates and outbound SSRF / allowlist protection
# ---------------------------------------------------------------------------


def test_gates_disabled_unapproved_policy_off_and_in_app(db_session, external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    calls = _install_post(monkeypatch, response={"code": 0})

    disabled = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/a"}, enabled=False)
    assert channel_adapters.send_external_channel(disabled, _msg(), db=db).provider_code == "channel_disabled"
    unapproved = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/b"}, approved=False)
    assert channel_adapters.send_external_channel(unapproved, _msg(), db=db).provider_code == "channel_not_approved"
    in_app = _make_channel(db, kind="in_app", config={"channel": "in_app"})
    in_app_result = channel_adapters.send_external_channel(in_app, _msg(), db=db)
    assert in_app_result.status == "failed" and in_app_result.provider_code == "in_app_not_external"
    assert in_app_result.receipt.get("inApp") is True
    assert calls == []

    # Outbound policy off (env/database) blocks even an approved enabled channel.
    row = db.scalar(select(AppSetting).where(AppSetting.key == "outbound"))
    row.value = {"externalDeliveryEnabled": False}
    db.commit()
    approved = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/c"})
    policy_off = channel_adapters.send_external_channel(approved, _msg(), db=db)
    assert policy_off.status == "failed" and policy_off.provider_code == "external_delivery_disabled"
    assert policy_off.receipt.get("blocked") is True and calls == []


def test_ssrf_private_localhost_metadata_and_allowlist_rejected(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    calls = _install_post(monkeypatch, response={"code": 0})
    allowed = outbound_allowed

    blocked_urls = [
        ("https://localhost/hook", "outbound_blocked"),
        ("http://127.0.0.1:8080/hook", "outbound_blocked"),
        ("http://169.254.169.254/latest/meta-data/", "outbound_blocked"),
        ("https://evil.test/hook", "outbound_blocked"),
        ("ftp://hooks.example.test/hook", "invalid_url"),
        ("https://user:pass@hooks.example.test/hook", "invalid_url"),
    ]
    results = []
    for url, expected in blocked_urls:
        channel = _make_channel(db, kind="webhook", config={"webhookUrl": url})
        result = channel_adapters.send_external_channel(channel, _msg(), db=db)
        assert result.status == "failed" and result.retryable is False, url
        assert result.provider_code == expected, url
        assert result.receipt.get("configError") is True
        serialized = json.dumps(result.to_dict(), ensure_ascii=False)
        assert "user:pass" not in serialized and "169.254.169.254" not in serialized
        results.append(result)
    assert calls == []

    # Whitelisted suffix resolves to a private address -> rejected by collect.guard_outbound_url.
    allowed["ip"] = "10.0.0.5"
    private_dns_channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/hook"})
    private_dns = channel_adapters.send_external_channel(private_dns_channel, _msg(), db=db)
    assert private_dns.status == "failed" and private_dns.provider_code == "outbound_blocked"
    assert calls == []

    allowed["ip"] = "93.184.216.34"
    allowed["fail"] = True
    dns_fail_channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/hook"})
    dns_fail = channel_adapters.send_external_channel(dns_fail_channel, _msg(), db=db)
    assert dns_fail.status == "failed" and dns_fail.provider_code == "outbound_blocked"
    assert calls == []

    # Sanity: after restoring public DNS the same target passes validation and sends.
    allowed["fail"] = False
    _install_post(monkeypatch, response=channel_adapters.HttpResult(204, b""))
    sent = channel_adapters.send_external_channel(dns_fail_channel, _msg(), db=db)
    assert sent.status == "delivered"


# ---------------------------------------------------------------------------
# Admin channel API: redaction + real adapter test path
# ---------------------------------------------------------------------------


def test_channel_creation_redacts_nested_config_and_audit(admin, db_session):
    response = admin.post("/api/v1/admin/channels", json={
        "kind": "webhook",
        "name": "嵌套脱敏测试",
        "scopeId": "company",
        "config": {
            "webhookUrl": "https://hooks.example.test/hook/CREATE-SECRET-A",
            "nested": {"url": "https://hooks.example.test/hook/CREATE-SECRET-B", "safe": "ok"},
            "smtpPassRef": "env:SMTP_CREATE_PASS",
            "note": "保留",
        },
        "credentialRef": "cred-very-secret-9876",
    })
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["enabled"] is False and data["approved"] is False and data["external"] is True
    assert data["config"]["webhookUrl"] == "[redacted]"
    assert data["config"]["nested"]["url"] == "[redacted]"
    assert data["config"]["nested"]["safe"] == "ok"
    assert data["config"]["smtpPassRef"] == "[redacted]"
    assert data["config"]["note"] == "保留"
    assert data["credentialRefMasked"] == "****9876"
    listing = admin.get("/api/v1/admin/channels")
    for secret in ("CREATE-SECRET-A", "CREATE-SECRET-B", "SMTP_CREATE_PASS", "cred-very-secret-9876"):
        assert secret not in response.text and secret not in listing.text
    logs = admin.get("/api/v1/audit", params={"action": "admin.channel.create"}).json()["data"]
    audit_text = json.dumps(logs, ensure_ascii=False)
    for secret in ("CREATE-SECRET-A", "CREATE-SECRET-B", "SMTP_CREATE_PASS", "cred-very-secret-9876"):
        assert secret not in audit_text


def test_channel_test_api_uses_real_adapter_and_reports_real_failures(
    admin, external_enabled, outbound_allowed, monkeypatch
):
    db = external_enabled
    token = "API-TEST-WEBHOOK-SECRET"
    channel = _make_channel(
        db, kind="feishu", name="真实测试渠道",
        config={"webhookUrl": f"https://hooks.example.test/feishu/{token}"},
    )
    calls = _install_post(monkeypatch, response={"code": 0, "msg": "success"})

    ok = admin.post(f"/api/v1/admin/channels/{channel.id}/test", json={})
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["status"] == "delivered" and data["kind"] == "feishu"
    assert data["mock"] is False and data["noExternalRequest"] is False
    assert data["providerCode"] == "0" and data["httpStatus"] == 200
    assert data["receipt"]["channel"] == "feishu" and data["receipt"]["delivered"] is True
    assert len(calls) == 1 and calls[0]["payload"]["msg_type"] == "text"
    assert "渠道连通性测试消息" in calls[0]["payload"]["content"]["text"]
    assert token not in ok.text

    logs = admin.get("/api/v1/audit", params={"action": "admin.channel.test"}).json()["data"]
    assert logs["total"] >= 1
    assert token not in json.dumps(logs, ensure_ascii=False)

    # Transient provider failure: real retry_wait status in error body, never fake success.
    _install_post(monkeypatch, response=channel_adapters.HttpResult(503, b""))
    retry = admin.post(f"/api/v1/admin/channels/{channel.id}/test", json={})
    assert retry.status_code == 503
    error = retry.json()["error"]
    assert error["code"] == "CHANNEL_TEST_RETRY_WAIT" and error["retryable"] is True
    assert error["result"]["status"] == "retry_wait"
    assert error["result"]["providerCode"] == "http_503" and error["result"]["httpStatus"] == 503
    assert error["result"]["receipt"]["channel"] == "feishu"
    assert token not in retry.text

    # Ambiguous timeout: unknown result, no blind retry implied.
    _install_post(monkeypatch, error=httpx.ReadTimeout(f"timeout {token}"))
    unknown = admin.post(f"/api/v1/admin/channels/{channel.id}/test", json={})
    assert unknown.status_code == 504
    assert unknown.json()["error"]["code"] == "CHANNEL_TEST_RESULT_UNKNOWN"
    assert unknown.json()["error"]["result"]["status"] == "unknown"
    assert token not in unknown.text

    # Permanent provider rejection: failed result with receipt.
    _install_post(monkeypatch, response=channel_adapters.HttpResult(403, b'{"msg":"denied"}'))
    failed = admin.post(f"/api/v1/admin/channels/{channel.id}/test", json={})
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "CHANNEL_TEST_FAILED"
    assert failed.json()["error"]["result"]["status"] == "failed"
    assert failed.json()["error"]["result"]["retryable"] is False
    assert failed.json()["error"]["result"]["receipt"]["channel"] == "feishu"
    assert token not in failed.text

    db.expire_all()
    results = [row.result for row in db.scalars(select(AuditLog).where(AuditLog.action == "admin.channel.test")).all()]
    assert "ok" in results and "failed" in results

    # New channel with no real endpoint/credentials -> 422 config error, no network.
    calls = _install_post(monkeypatch, response={"code": 0})
    unconfigured = _make_channel(db, kind="webhook", config={"note": "待补充"})
    missing = admin.post(f"/api/v1/admin/channels/{unconfigured.id}/test", json={})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "CHANNEL_CONFIG_INVALID"
    assert calls == []

    # Missing DingTalk signing secret -> 422, no network.
    no_secret = _make_channel(db, kind="dingtalk", config={"webhookUrl": "https://hooks.example.test/dingtalk"})
    missing_secret = admin.post(f"/api/v1/admin/channels/{no_secret.id}/test", json={})
    assert missing_secret.status_code == 422
    assert missing_secret.json()["error"]["code"] == "CHANNEL_CONFIG_INVALID"
    assert calls == []

    # Legacy seeded placeholder keeps the existing "adapter not configured" contract, never success.
    legacy = db.get(Channel, "chn-external-sample")
    legacy.enabled = True
    legacy.approved = True
    db.commit()
    legacy_response = admin.post("/api/v1/admin/channels/chn-external-sample/test", json={})
    assert legacy_response.status_code == 503
    assert legacy_response.json()["error"]["code"] == "EXTERNAL_ADAPTER_NOT_CONFIGURED"
    assert "receipt" not in legacy_response.text and "delivered" not in legacy_response.text.lower()
    assert calls == []

    # In-app testing remains a local record with mock semantics.
    in_app = _make_channel(db, kind="in_app", config={"channel": "in_app"})
    in_app_response = admin.post(f"/api/v1/admin/channels/{in_app.id}/test", json={})
    assert in_app_response.status_code == 200
    assert in_app_response.json()["data"]["mock"] is True
    assert in_app_response.json()["data"]["receipt"]["state"] == "delivered"


# ---------------------------------------------------------------------------
# Worker: deliver_pending external state machine
# ---------------------------------------------------------------------------


def test_worker_external_delivered_and_group_chat_privacy(
    external_enabled, outbound_allowed, monkeypatch
):
    db = external_enabled
    from workers.jobs import deliver_pending

    webhook = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/generic/worker"})
    delivery = _make_delivery(db, webhook, payload={"title": "外部标题", "summary": "外部摘要", "url": "https://example.com/e"})
    calls = _install_post(monkeypatch, response=channel_adapters.HttpResult(204, b""))
    now = utcnow()
    result = deliver_pending(limit=100, now=now)
    assert result["delivered"] >= 1
    db.expire_all()
    row = db.get(Delivery, delivery.id)
    assert row.state == "delivered" and row.delivered_at is not None
    assert row.last_error is None and row.next_attempt_at is None
    assert row.attempt_count == 1
    receipts = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == delivery.id)).all()
    assert receipts and receipts[-1].state == "delivered"
    assert receipts[-1].receipt["channel"] == "webhook"
    assert calls[0]["payload"]["title"] == "外部标题" and calls[0]["payload"]["text"] == "外部摘要"
    assert calls[0]["payload"]["deliveryId"] == delivery.id

    # Group bots cannot verify members: default notice carries no internal title/body.
    feishu = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/worker"})
    private_delivery = _make_delivery(db, feishu, payload={"title": "内部机密标题", "summary": "内部机密摘要"})
    calls = _install_post(monkeypatch, response={"code": 0})
    second = deliver_pending(limit=100, now=now + timedelta(seconds=5))
    assert second["delivered"] >= 1
    db.expire_all()
    assert db.get(Delivery, private_delivery.id).state == "delivered"
    sent_payload = json.dumps(calls[0]["payload"], ensure_ascii=False)
    assert "内部机密标题" not in sent_payload and "内部机密摘要" not in sent_payload
    assert calls[0]["payload"]["msg_type"] == "text"
    # Explicit opt-in is the only way full content reaches a group bot.
    feishu.config = {"webhookUrl": "https://hooks.example.test/feishu/worker", "includeContent": True}
    db.commit()
    opt_in_delivery = _make_delivery(db, feishu, payload={"title": "可选标题", "summary": "可选摘要"})
    calls = _install_post(monkeypatch, response={"code": 0})
    deliver_pending(limit=100, now=now + timedelta(seconds=10))
    db.expire_all()
    assert db.get(Delivery, opt_in_delivery.id).state == "delivered"
    assert "可选标题" in calls[0]["payload"]["content"]["text"]


def test_worker_external_retry_backoff_then_dead(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    from workers.jobs import deliver_pending

    channel = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/retry"})
    delivery = _make_delivery(db, channel)
    calls = _install_post(monkeypatch, response=channel_adapters.HttpResult(503, b""))
    base = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    first = deliver_pending(limit=100, now=base)
    assert first["retryWait"] >= 1
    db.expire_all()
    row = db.get(Delivery, delivery.id)
    assert row.state == "retry_wait" and row.attempt_count == 1
    assert _aware(row.next_attempt_at) == base + timedelta(minutes=1)
    assert row.last_error == "http_503"
    receipt = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == delivery.id)).all()[-1]
    assert receipt.state == "retry_wait" and receipt.receipt["retryInMinutes"] == 1

    second_at = base + timedelta(minutes=2)
    deliver_pending(limit=100, now=second_at)
    db.expire_all()
    row = db.get(Delivery, delivery.id)
    assert row.state == "retry_wait" and row.attempt_count == 2
    assert _aware(row.next_attempt_at) == second_at + timedelta(minutes=5)

    third_at = second_at + timedelta(minutes=6)
    deliver_pending(limit=100, now=third_at)
    db.expire_all()
    row = db.get(Delivery, delivery.id)
    assert row.state == "retry_wait" and row.attempt_count == 3
    assert _aware(row.next_attempt_at) == third_at + timedelta(minutes=30)

    fourth_at = third_at + timedelta(minutes=31)
    fourth = deliver_pending(limit=100, now=fourth_at)
    assert fourth["dead"] >= 1
    db.expire_all()
    row = db.get(Delivery, delivery.id)
    assert row.state == "dead" and row.attempt_count == 4
    assert row.next_attempt_at is None and row.delivered_at is None
    assert row.last_error == "http_503"
    receipt = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == delivery.id)).all()[-1]
    assert receipt.state == "dead"
    assert len(calls) == 4


def test_worker_external_unknown_never_auto_retried_and_batch_continues(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    from workers.jobs import deliver_pending

    token = "WORKER-TIMEOUT-SECRET"
    failing = _make_channel(db, kind="feishu", config={"webhookUrl": f"https://hooks.example.test/feishu/{token}"})
    now = utcnow()
    unknown_delivery = _make_delivery(db, failing, key="worker-unknown-delivery", created_at=now)
    _install_post(monkeypatch, error=httpx.ReadTimeout(f"timeout {token}"))
    first = deliver_pending(limit=100, now=now)
    assert first["unknown"] >= 1
    db.expire_all()
    row = db.get(Delivery, unknown_delivery.id)
    assert row.state == "unknown" and row.next_attempt_at is None and row.delivered_at is None
    assert row.last_error == "timeout"
    receipt = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == unknown_delivery.id)).all()[-1]
    assert receipt.state == "unknown" and receipt.receipt.get("uncertain") is True
    assert token not in json.dumps(receipt.receipt, ensure_ascii=False)

    calls = _install_post(monkeypatch, error=httpx.ReadTimeout(f"timeout {token}"))
    later = deliver_pending(limit=100, now=now + timedelta(days=1))
    assert calls == [], "unknown deliveries must never be auto-retried"
    db.expire_all()
    assert db.get(Delivery, unknown_delivery.id).state == "unknown"
    assert later["attempted"] == 0

    # A failing delivery must not stop the rest of the batch.
    fail_channel = _make_channel(db, kind="feishu", config={"webhookUrl": "https://hooks.example.test/feishu/fail-batch"})
    ok_channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/generic/ok-batch"})
    first_d = _make_delivery(db, fail_channel, created_at=now + timedelta(days=2))
    second_d = _make_delivery(db, ok_channel, created_at=now + timedelta(days=2, seconds=1))

    batch_calls = []

    def fake_post(url, payload, *, headers=None, timeout=10.0):
        batch_calls.append(url)
        if "fail-batch" in url:
            raise httpx.ConnectError(f"reset {token}")
        return channel_adapters.HttpResult(204, b"")

    monkeypatch.setattr(channel_adapters, "_post_json", fake_post)
    batch = deliver_pending(limit=100, now=now + timedelta(days=2, minutes=1))
    assert batch["attempted"] == 2 and batch["unknown"] == 1 and batch["delivered"] == 1
    db.expire_all()
    assert db.get(Delivery, first_d.id).state == "unknown"
    assert db.get(Delivery, second_d.id).state == "delivered"
    assert len(batch_calls) == 2


def test_worker_external_permanent_failure_config_error_and_digest_skip(external_enabled, outbound_allowed, monkeypatch):
    db = external_enabled
    from workers.jobs import deliver_pending

    now = utcnow()
    channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/generic/permanent"})
    permanent = _make_delivery(db, channel, created_at=now)
    _install_post(monkeypatch, response=channel_adapters.HttpResult(403, b"denied"))
    result = deliver_pending(limit=100, now=now)
    assert result["dead"] >= 1
    db.expire_all()
    row = db.get(Delivery, permanent.id)
    assert row.state == "dead" and row.last_error == "http_403" and row.next_attempt_at is None
    receipt = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == permanent.id)).all()[-1]
    assert receipt.state == "dead" and receipt.receipt.get("retryable") is False

    # Permanent configuration error: failed (not retried), no network, safe error code.
    ding = _make_channel(db, kind="dingtalk", config={"webhookUrl": "https://hooks.example.test/dingtalk/no-secret"})
    config_error = _make_delivery(db, ding, created_at=now + timedelta(seconds=1))
    calls = _install_post(monkeypatch, response={"errcode": 0})
    deliver_pending(limit=100, now=now + timedelta(seconds=2))
    db.expire_all()
    row = db.get(Delivery, config_error.id)
    assert row.state == "failed" and row.last_error == "channel_config_error"
    assert row.next_attempt_at is None and calls == []
    receipt = db.scalars(select(DeliveryReceipt).where(DeliveryReceipt.delivery_id == config_error.id)).all()[-1]
    assert receipt.state == "failed" and receipt.receipt.get("configError") is True
    assert "missing_secret" == receipt.receipt.get("providerCode")

    # Legacy seeded placeholder preserves its existing worker error code.
    legacy_channel = db.get(Channel, "chn-external-sample")
    legacy_channel.enabled = True
    legacy_channel.approved = True
    db.commit()
    legacy = _make_delivery(db, legacy_channel, created_at=now + timedelta(seconds=3))
    _install_post(monkeypatch, response=channel_adapters.HttpResult(204, b""))
    deliver_pending(limit=100, now=now + timedelta(seconds=4))
    db.expire_all()
    row = db.get(Delivery, legacy.id)
    assert row.state == "failed" and row.last_error == "external_adapter_not_configured"

    # Digest rows remain owned by rule evaluation; deliver_pending never sends them.
    digest_channel = _make_channel(db, kind="webhook", config={"webhookUrl": "https://hooks.example.test/generic/digest"})
    digest = _make_delivery(
        db, digest_channel, kind="digest", state="scheduled",
        payload={"items": [{"eventId": "evt-1", "title": "摘要"}]},
        created_at=now + timedelta(seconds=5), scheduled_for=now - timedelta(minutes=1),
    )
    calls = _install_post(monkeypatch, response=channel_adapters.HttpResult(204, b""))
    deliver_pending(limit=100, now=now + timedelta(seconds=10))
    db.expire_all()
    assert db.get(Delivery, digest.id).state == "scheduled"
    assert calls == []
