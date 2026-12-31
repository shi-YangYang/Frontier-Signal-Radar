from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api._local_http import (
    HTTPAction,
    LocalHTTPServer,
    LocalOIDCIdentityProvider,
    OIDC_ACCESS_TOKEN_SENTINEL,
)
from app import db as db_module
from app.config import get_settings, reset_settings_cache
from app.models import (
    AppSetting,
    AuditLog,
    Channel,
    Delivery,
    DeliveryReceipt,
    Membership,
    User,
)
from app.services import channel_adapters, collect, oidc

CLIENT_ID = "fsr-real-local-oidc-client"
CLIENT_SECRET = "REAL-LOCAL-IDP-CLIENT-SECRET-83b1d0"
REDIRECT_URI = "http://testserver/api/v1/auth/oidc/callback"
STATE_SECRET_KEY = "real-transport-tests-state-signing-key"


@pytest.fixture(autouse=True)
def _loopback_transport_environment(monkeypatch):
    # Keep any environment HTTP proxy from intercepting loopback calls.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    oidc.clear_caches()
    yield
    oidc.clear_caches()


def _aware(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# Real loopback channel delivery tests
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(backend):
    session = db_module.SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def external_ready(db_session, monkeypatch):
    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "1")
    reset_settings_cache()
    row = db_session.scalar(select(AppSetting).where(AppSetting.key == "outbound"))
    if row is None:
        row = AppSetting(key="outbound", value={"externalDeliveryEnabled": True})
        db_session.add(row)
    else:
        row.value = {"externalDeliveryEnabled": True}
    db_session.commit()
    yield db_session


@pytest.fixture()
def allow_loopback_only(monkeypatch):
    original_guard = collect.guard_outbound_url
    state = {"port": None}

    def guarded(url: str) -> None:
        try:
            parsed = urlsplit(url)
            permitted = (
                parsed.scheme == "http"
                and parsed.hostname == "127.0.0.1"
                and state["port"] is not None
                and parsed.port == state["port"]
            )
        except ValueError:
            permitted = False
        if not permitted:
            original_guard(url)

    monkeypatch.setattr(collect, "guard_outbound_url", guarded)

    def allow(port: int) -> None:
        state["port"] = int(port)

    return allow


def _make_channel(db, *, kind: str, url: str) -> Channel:
    channel = Channel(
        id=f"chn-real-{uuid.uuid4().hex[:12]}",
        kind=kind,
        name="真实传输测试渠道",
        scope_id="team-product",
        config={"webhookUrl": url},
        enabled=True,
        approved=True,
    )
    db.add(channel)
    db.commit()
    return channel


def _make_delivery(db, channel: Channel, *, key: str, payload: dict) -> Delivery:
    moment = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    delivery = Delivery(
        delivery_key=key,
        channel_id=channel.id,
        recipient_user_id="usr_analyst",
        event_id="evt-1",
        event_revision_id="evr-1",
        event_rev=1,
        mode="event",
        kind="alert",
        state="pending",
        payload=payload,
        created_at=moment,
        updated_at=moment,
    )
    db.add(delivery)
    db.commit()
    return delivery


def _receipts(db, delivery_id: str):
    db.expire_all()
    return db.scalars(
        select(DeliveryReceipt)
        .where(DeliveryReceipt.delivery_id == delivery_id)
        .order_by(DeliveryReceipt.created_at.asc(), DeliveryReceipt.id.asc())
    ).all()


def test_real_http_disconnect_after_full_request_is_unknown_and_never_retried(
    external_ready, allow_loopback_only, caplog
):
    db = external_ready
    secret = "REAL-WEBHOOK-SECRET-4b7e"
    with LocalHTTPServer(lambda _request: HTTPAction(drop=True)) as server:
        allow_loopback_only(server.port)
        url = f"{server.base_url}/hooks/notify/{secret}?token={secret}"
        channel = _make_channel(db, kind="webhook", url=url)
        delivery = _make_delivery(
            db,
            channel,
            key=f"real-drop-{uuid.uuid4().hex}",
            payload={
                "title": "真实断连测试标题",
                "summary": "真实断连摘要",
                "url": "https://example.invalid/event",
            },
        )
        base = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
        caplog.set_level(logging.INFO)

        from workers.jobs import deliver_pending

        first = deliver_pending(limit=100, now=base)
        assert first["unknown"] >= 1

        assert len(server.requests) == 1
        seen = server.requests[0]
        assert seen.method == "POST"
        parsed_path = urlsplit(seen.path)
        assert parsed_path.path == f"/hooks/notify/{secret}"
        assert f"token={secret}" in parsed_path.query
        assert seen.headers["accept"] == "application/json"
        assert seen.headers["content-type"].startswith("application/json")
        sent_payload = seen.json()
        assert sent_payload["title"] == "真实断连测试标题"
        assert sent_payload["text"] == "真实断连摘要"
        assert sent_payload["deliveryId"] == delivery.id

        db.expire_all()
        row = db.get(Delivery, delivery.id)
        assert row.state == "unknown"
        assert row.attempt_count == 1
        assert row.delivered_at is None
        assert row.next_attempt_at is None
        assert row.last_error == "transport_error"
        receipts = _receipts(db, delivery.id)
        assert len(receipts) == 1
        receipt = receipts[-1]
        assert receipt.state == "unknown"
        assert receipt.receipt["state"] == "unknown"
        assert receipt.receipt["attempt"] == 1
        assert receipt.receipt["uncertain"] is True
        assert receipt.receipt["acknowledged"] is False
        assert receipt.receipt.get("delivered") is not True
        assert receipt.receipt["httpStatus"] is None
        assert receipt.receipt["providerCode"] == "transport_error"

        serialized_receipt = json.dumps(receipt.receipt, ensure_ascii=False)
        assert secret not in serialized_receipt
        assert server.base_url not in serialized_receipt
        assert server.base_url not in caplog.text
        assert secret not in caplog.text

        later = deliver_pending(limit=100, now=base + timedelta(days=2))
        assert later["unknown"] == 0
        assert later["attempted"] == 0
        assert len(server.requests) == 1, "unknown deliveries must never be auto-retried"
        row = db.get(Delivery, delivery.id)
        assert row.state == "unknown"
        assert row.attempt_count == 1
        assert row.next_attempt_at is None
        assert len(_receipts(db, delivery.id)) == 1
        assert server.base_url not in caplog.text
        assert secret not in caplog.text


@pytest.mark.parametrize(
    "kind,first_body,first_content_type,success_status,success_body,success_content_type,expected_code",
    [
        (
            "webhook",
            b'{"error":"maintenance"}',
            "application/json",
            204,
            b"",
            None,
            "http_204",
        ),
        (
            "feishu",
            b"service temporarily unavailable",
            "text/plain",
            200,
            b'{"code":0,"msg":"ok"}',
            "application/json",
            "0",
        ),
    ],
    ids=["webhook-503-to-204", "feishu-503-to-code-zero"],
)
def test_real_http_503_recovers_only_after_retry_window(
    external_ready,
    allow_loopback_only,
    caplog,
    kind,
    first_body,
    first_content_type,
    success_status,
    success_body,
    success_content_type,
    expected_code,
):
    db = external_ready
    secret = f"REAL-{kind.upper()}-SECRET-9c21"
    attempt_state = {"count": 0}

    def responder(_request):
        attempt_state["count"] += 1
        if attempt_state["count"] == 1:
            return HTTPAction(
                status=503,
                body=first_body,
                headers={"Content-Type": first_content_type},
            )
        headers = {"Content-Type": success_content_type} if success_content_type else {}
        return HTTPAction(status=success_status, body=success_body, headers=headers)

    with LocalHTTPServer(responder) as server:
        allow_loopback_only(server.port)
        url = f"{server.base_url}/hooks/{kind}/{secret}?access_token={secret}"
        channel = _make_channel(db, kind=kind, url=url)
        delivery = _make_delivery(
            db,
            channel,
            key=f"real-retry-{uuid.uuid4().hex}",
            payload={
                "title": "真实重试测试标题",
                "summary": "真实重试摘要",
                "url": "https://example.invalid/event",
            },
        )
        base = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
        caplog.set_level(logging.INFO)

        from workers.jobs import deliver_pending

        first = deliver_pending(limit=100, now=base)
        assert first["retryWait"] >= 1
        assert len(server.requests) == 1
        seen = server.requests[0]
        assert seen.method == "POST"
        assert urlsplit(seen.path).path == f"/hooks/{kind}/{secret}"
        assert f"access_token={secret}" in urlsplit(seen.path).query
        assert seen.headers["content-type"].startswith("application/json")
        request_payload = seen.json()
        if kind == "webhook":
            assert request_payload["title"] == "真实重试测试标题"
            assert request_payload["text"] == "真实重试摘要"
            assert request_payload["deliveryId"] == delivery.id
        else:
            assert request_payload["msg_type"] == "text"
            serialized_payload = json.dumps(request_payload, ensure_ascii=False)
            assert "真实重试测试标题" not in serialized_payload
            assert "真实重试摘要" not in serialized_payload

        db.expire_all()
        row = db.get(Delivery, delivery.id)
        assert row.state == "retry_wait"
        assert row.attempt_count == 1
        assert row.last_error == "http_503"
        assert _aware(row.next_attempt_at) == base + timedelta(minutes=1)
        assert row.delivered_at is None
        receipts = _receipts(db, delivery.id)
        assert len(receipts) == 1
        receipt = receipts[-1]
        assert receipt.state == "retry_wait"
        assert receipt.receipt["state"] == "retry_wait"
        assert receipt.receipt["httpStatus"] == 503
        assert receipt.receipt["providerCode"] == "http_503"
        assert receipt.receipt["retryable"] is True
        assert receipt.receipt["retryInMinutes"] == 1
        assert receipt.receipt["attempt"] == 1
        assert receipt.receipt["delivered"] is False
        assert receipt.receipt["acknowledged"] is False

        early = deliver_pending(limit=100, now=base + timedelta(seconds=30))
        assert early["attempted"] == 0
        assert len(server.requests) == 1
        row = db.get(Delivery, delivery.id)
        assert row.state == "retry_wait"
        assert row.attempt_count == 1
        assert _aware(row.next_attempt_at) == base + timedelta(minutes=1)

        second_at = base + timedelta(seconds=61)
        second = deliver_pending(limit=100, now=second_at)
        assert second["delivered"] >= 1
        assert len(server.requests) == 2
        db.expire_all()
        row = db.get(Delivery, delivery.id)
        assert row.state == "delivered"
        assert row.attempt_count == 2
        assert row.last_error is None
        assert row.next_attempt_at is None
        assert _aware(row.delivered_at) == second_at
        receipts = _receipts(db, delivery.id)
        assert len(receipts) == 2
        final_receipt = receipts[-1]
        assert final_receipt.state == "delivered"
        assert final_receipt.receipt["state"] == "delivered"
        assert final_receipt.receipt["httpStatus"] == success_status
        assert final_receipt.receipt["providerCode"] == expected_code
        assert final_receipt.receipt["attempt"] == 2
        assert final_receipt.receipt["retryable"] is False
        assert final_receipt.receipt["delivered"] is True
        assert final_receipt.receipt["acknowledged"] is True
        assert final_receipt.receipt.get("uncertain") is not True

        for receipt in receipts:
            serialized_receipt = json.dumps(receipt.receipt, ensure_ascii=False)
            assert secret not in serialized_receipt
            assert server.base_url not in serialized_receipt
        assert server.base_url not in caplog.text
        assert secret not in caplog.text


# ---------------------------------------------------------------------------
# Real loopback OIDC IdP tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def oidc_rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture()
def idp(oidc_rsa_key):
    provider = LocalOIDCIdentityProvider(
        private_key=oidc_rsa_key,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
    )
    try:
        yield provider
    finally:
        provider.close()


@pytest.fixture()
def oidc_client(backend):
    client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()


def _env_value(value) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if value is None:
        return ""
    return str(value)


def configure_oidc(monkeypatch, idp: LocalOIDCIdentityProvider, **overrides) -> None:
    env = {
        "FSR_OIDC_ENABLED": "1",
        "FSR_OIDC_ISSUER": idp.issuer,
        "FSR_OIDC_CLIENT_ID": CLIENT_ID,
        "FSR_OIDC_CLIENT_SECRET": CLIENT_SECRET,
        "FSR_OIDC_REDIRECT_URI": REDIRECT_URI,
        "FSR_OIDC_AUTHORIZATION_ENDPOINT": "",
        "FSR_OIDC_TOKEN_ENDPOINT": "",
        "FSR_OIDC_JWKS_URI": "",
        "FSR_OIDC_USERINFO_ENDPOINT": "",
        "FSR_OIDC_SCOPES": "openid profile email",
        "FSR_OIDC_ALLOWED_DOMAINS": "example.test",
        "FSR_OIDC_AUTO_PROVISION": "1",
        "FSR_OIDC_ADMIN_ROLE": "fsr-admin",
        "FSR_OIDC_REQUIRE_EMAIL_VERIFIED": "1",
        "FSR_OIDC_HTTP_TIMEOUT_SECONDS": "2.0",
        "FSR_SECRET_KEY": STATE_SECRET_KEY,
        "FSR_AUTH_LOCAL_ENABLED": "1",
    }
    for key, value in overrides.items():
        env["FSR_" + key.upper()] = _env_value(value)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    reset_settings_cache()
    oidc.clear_caches()


def _count_users(session, email: str = None) -> int:
    session.expire_all()
    statement = select(func.count()).select_from(User)
    if email is not None:
        statement = statement.where(User.email == email)
    return int(session.scalar(statement) or 0)


def _start_login(client: TestClient, idp: LocalOIDCIdentityProvider, next_path: str = None):
    params = {"next": next_path} if next_path else {}
    response = client.get("/api/v1/auth/oidc/start", params=params)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    parsed = urlsplit(location)
    assert f"{parsed.scheme}://{parsed.netloc}" == idp.issuer
    assert parsed.path == "/authorize"
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT_URI
    assert query["scope"] == "openid profile email"
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"] and query["state"] and query["nonce"]
    assert CLIENT_SECRET not in location
    assert "code_verifier" not in query

    set_cookies = response.headers.get_list("set-cookie")
    state_cookie_line = next(line for line in set_cookies if line.startswith(oidc.STATE_COOKIE + "="))
    lowered = state_cookie_line.lower()
    assert "httponly" in lowered
    assert "samesite=lax" in lowered
    assert "path=/" in lowered
    assert "max-age=600" in lowered
    state_cookie = client.cookies.get(oidc.STATE_COOKIE)
    assert state_cookie and state_cookie != query["state"]

    approval = idp.approve(location)
    assert approval["state"] == query["state"]
    assert approval["location"].startswith(REDIRECT_URI + "?")
    return {
        "query": query,
        "code": approval["code"],
        "state_cookie": state_cookie,
        "start_response": response,
        "authorize_url": location,
    }


def _callback(client: TestClient, code: str, state: str):
    return client.get("/api/v1/auth/oidc/callback", params={"code": code, "state": state})


def _assert_failed_redirect(
    response,
    client: TestClient,
    session,
    reason: str,
    *,
    secrets=(),
    caplog=None,
):
    assert response.status_code == 302, response.text
    assert response.headers["location"] == "/login?error=oidc_failed"
    cookies_text = "\n".join(response.headers.get_list("set-cookie"))
    assert "fsr_session=" not in cookies_text
    assert client.cookies.get("fsr_session") is None
    assert client.cookies.get(oidc.STATE_COOKIE) is None
    session.expire_all()
    rows = session.scalars(
        select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.result == "failed")
    ).all()
    reasons = [
        row.diff.get("reason")
        for row in rows
        if isinstance(row.diff, dict) and row.diff.get("provider") == "oidc"
    ]
    assert reason in reasons, reasons
    surfaces = [
        response.text or "",
        response.headers.get("location", ""),
        cookies_text,
        json.dumps([row.diff for row in rows], default=str, ensure_ascii=False),
    ]
    if caplog is not None:
        surfaces.append(caplog.text)
    for secret in secrets:
        if not secret:
            continue
        for surface in surfaces:
            assert secret not in surface


def _assert_surfaces_clean(session, secrets, caplog=None, responses=()):
    session.expire_all()
    rows = session.scalars(select(AuditLog)).all()
    surfaces = [json.dumps([row.diff for row in rows], default=str, ensure_ascii=False)]
    for response in responses:
        surfaces.append(response.text or "")
        surfaces.append("\n".join(f"{key}: {value}" for key, value in response.headers.items()))
    if caplog is not None:
        surfaces.append(caplog.text)
    for secret in secrets:
        if not secret:
            continue
        for surface in surfaces:
            assert secret not in surface


def test_real_oidc_http_flow_provisions_user_and_establishes_session(
    oidc_client, idp, monkeypatch, session, caplog
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="Example.Test")
    idp.subject = "sub-real-alice"
    idp.email = "Alice.OIDC@Example.Test"
    idp.email_verified = True
    idp.name = "Alice Local"
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    login = _start_login(oidc_client, idp, next_path="/reports?tab=mine")
    query = login["query"]
    assert idp.discovery_fetches == 1
    assert idp.jwks_fetches == 0
    assert idp.token_requests == []

    response = _callback(oidc_client, login["code"], query["state"])
    assert response.status_code == 302, response.text
    assert response.headers["location"] == "/reports?tab=mine"
    assert oidc_client.cookies.get(oidc.STATE_COOKIE) is None
    assert oidc_client.cookies.get("fsr_session") is not None
    assert oidc_client.cookies.get("fsr_csrf") is not None
    callback_cookies = "\n".join(response.headers.get_list("set-cookie"))
    session_line = next(
        line for line in response.headers.get_list("set-cookie") if line.startswith("fsr_session=")
    ).lower()
    assert "httponly" in session_line and "samesite=lax" in session_line and "path=/" in session_line
    assert "fsr_csrf=" in callback_cookies

    assert idp.discovery_fetches == 1
    assert idp.jwks_fetches == 1
    assert len(idp.token_requests) == 1
    assert idp.last_pkce_verified is True
    form = idp.last_token_form
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == login["code"]
    assert form["redirect_uri"] == REDIRECT_URI
    assert form["client_id"] == CLIENT_ID
    assert "client_secret" not in form
    assert oidc.pkce_challenge(form["code_verifier"]) == query["code_challenge"]
    assert idp.last_token_headers["content-type"].startswith("application/x-www-form-urlencoded")
    authorization = idp.last_token_headers["authorization"]
    assert authorization.startswith("Basic ")
    decoded_basic = base64.b64decode(authorization.split(" ", 1)[1]).decode("utf-8")
    assert decoded_basic == f"{CLIENT_ID}:{CLIENT_SECRET}"
    assert idp.last_id_token is not None
    token_claims = jwt.decode(idp.last_id_token, options={"verify_signature": False})
    assert token_claims["iss"] == idp.issuer
    assert token_claims["aud"] == CLIENT_ID
    assert token_claims["azp"] == CLIENT_ID
    assert token_claims["sub"] == "sub-real-alice"
    assert token_claims["email"] == "Alice.OIDC@Example.Test"
    assert token_claims["email_verified"] is True
    assert token_claims["nonce"] == query["nonce"]
    assert token_claims["exp"] > token_claims["iat"]

    session.expire_all()
    users = session.scalars(select(User).where(User.email == "alice.oidc@example.test")).all()
    assert len(users) == 1
    user = users[0]
    assert _count_users(session) == before_total + 1
    assert user.issuer == idp.issuer and user.subject == "sub-real-alice"
    assert user.password_hash is None
    assert user.status == "active"
    assert user.roles == []
    assert user.display_name == "Alice Local"
    memberships = session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    company_memberships = [item for item in memberships if item.scope_id == "company"]
    assert len(company_memberships) == 1
    assert company_memberships[0].role == "employee"
    assert company_memberships[0].is_responsible is False

    session.expire_all()
    audit_rows = session.scalars(select(AuditLog)).all()
    assert any(
        row.action == "auth.oidc.created" and row.result == "ok" and row.object_id == user.id
        for row in audit_rows
    )
    assert any(
        row.action == "auth.login"
        and row.result == "ok"
        and isinstance(row.diff, dict)
        and row.diff.get("provider") == "oidc"
        and row.diff.get("userId") == user.id
        for row in audit_rows
    )

    secrets = (
        CLIENT_SECRET,
        OIDC_ACCESS_TOKEN_SENTINEL,
        idp.last_id_token,
        login["code"],
        form["code_verifier"],
    )
    _assert_surfaces_clean(session, secrets, caplog=caplog, responses=(login["start_response"], response))
    assert idp.issuer not in response.text
    assert idp.issuer not in response.headers.get("location", "")

    me = oidc_client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    me_user = me.json()["data"]["user"]
    assert me_user["id"] == user.id
    assert me_user["email"] == "alice.oidc@example.test"
    providers = oidc_client.get("/api/v1/auth/providers")
    assert providers.status_code == 200
    provider_data = providers.json()["data"]
    assert provider_data["oidc"] is True
    assert provider_data["oidcProvider"]["enabled"] is True
    oidc_provider = next(item for item in provider_data["providers"] if item["id"] == "oidc")
    assert oidc_provider["status"] == "configured"


def test_real_oidc_binds_verified_existing_local_account(
    oidc_client, idp, monkeypatch, session, caplog
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="frontier.local")
    idp.subject = "sub-real-analyst"
    idp.email = "analyst@frontier.local"
    idp.email_verified = True
    idp.name = "Local Analyst"
    session.expire_all()
    before = session.get(User, "usr_analyst")
    assert before.issuer is None and before.subject is None
    before_hash = before.password_hash
    before_policy = before.policy_version
    before_roles = list(before.roles or [])
    before_total = _count_users(session)
    before_memberships = int(
        session.scalar(
            select(func.count()).select_from(Membership).where(Membership.user_id == "usr_analyst")
        )
        or 0
    )
    caplog.set_level(logging.INFO)

    login = _start_login(oidc_client, idp)
    response = _callback(oidc_client, login["code"], login["query"]["state"])
    assert response.status_code == 302
    assert response.headers["location"] == "/portal"

    session.expire_all()
    bound = session.get(User, "usr_analyst")
    assert bound.issuer == idp.issuer and bound.subject == "sub-real-analyst"
    assert bound.password_hash == before_hash
    assert bound.policy_version == before_policy + 1
    assert bound.roles == before_roles
    assert _count_users(session) == before_total
    after_memberships = int(
        session.scalar(
            select(func.count()).select_from(Membership).where(Membership.user_id == "usr_analyst")
        )
        or 0
    )
    assert after_memberships == before_memberships
    audit_rows = session.scalars(select(AuditLog)).all()
    assert any(
        row.action == "auth.oidc.bound" and row.result == "ok" and row.object_id == "usr_analyst"
        for row in audit_rows
    )
    _assert_surfaces_clean(
        session,
        (CLIENT_SECRET, OIDC_ACCESS_TOKEN_SENTINEL, idp.last_id_token, login["code"], login["state_cookie"]),
        caplog=caplog,
        responses=(response,),
    )

    me = oidc_client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["data"]["user"]["id"] == "usr_analyst"

    local_client = TestClient(oidc_client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        local_login = local_client.post(
            "/api/v1/auth/login",
            json={"email": "analyst@frontier.local", "password": "demo1234!"},
        )
        assert local_login.status_code == 200
    finally:
        local_client.close()


def test_real_oidc_reuses_identity_and_rejects_state_code_replay(
    backend, idp, monkeypatch, session, caplog
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="example.test")
    idp.subject = "sub-real-replay"
    idp.email = "replay@example.test"
    idp.email_verified = True
    idp.name = "Replay User"
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    first_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        first_login = _start_login(first_client, idp)
        first_response = _callback(first_client, first_login["code"], first_login["query"]["state"])
        assert first_response.status_code == 302
        assert first_response.headers["location"] == "/portal"
        first_user_id = first_client.get("/api/v1/me").json()["data"]["user"]["id"]
    finally:
        first_client.close()
    assert len(idp.token_requests) == 1
    assert _count_users(session) == before_total + 1

    second_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        second_login = _start_login(second_client, idp)
        second_response = _callback(second_client, second_login["code"], second_login["query"]["state"])
        assert second_response.status_code == 302
        assert second_response.headers["location"] == "/portal"
        assert second_client.get("/api/v1/me").json()["data"]["user"]["id"] == first_user_id
    finally:
        second_client.close()
    assert len(idp.token_requests) == 2
    assert idp.discovery_fetches == 1
    assert _count_users(session) == before_total + 1
    assert _count_users(session, "replay@example.test") == 1
    session.expire_all()
    created_count = int(
        session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "auth.oidc.created")
        )
        or 0
    )
    assert created_count == 1

    replay_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        replay_client.cookies.set(
            oidc.STATE_COOKIE, first_login["state_cookie"], domain="testserver.local", path="/"
        )
        replay_response = _callback(replay_client, first_login["code"], first_login["query"]["state"])
        code_verifier = idp.last_token_form["code_verifier"]
        _assert_failed_redirect(
            replay_response,
            replay_client,
            session,
            "OIDC_STATE_REPLAYED",
            secrets=(
                CLIENT_SECRET,
                OIDC_ACCESS_TOKEN_SENTINEL,
                idp.last_id_token,
                first_login["code"],
                code_verifier,
            ),
            caplog=caplog,
        )
    finally:
        replay_client.close()
    assert len(idp.token_requests) == 2
    assert _count_users(session) == before_total + 1

    # A fresh state paired with the already-consumed authorization code is also rejected
    # by the real IdP's one-time code check.
    third_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        third_login = _start_login(third_client, idp)
        stale_code_response = _callback(
            third_client, first_login["code"], third_login["query"]["state"]
        )
        _assert_failed_redirect(
            stale_code_response,
            third_client,
            session,
            "OIDC_TOKEN_EXCHANGE_FAILED",
            secrets=(
                CLIENT_SECRET,
                OIDC_ACCESS_TOKEN_SENTINEL,
                idp.last_id_token,
                first_login["code"],
            ),
            caplog=caplog,
        )
    finally:
        third_client.close()
    assert len(idp.token_requests) == 3
    assert _count_users(session) == before_total + 1
    assert _count_users(session, "replay@example.test") == 1


def test_real_oidc_disabled_user_is_rejected_without_reactivation(
    backend, idp, monkeypatch, session, caplog
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="example.test")
    idp.subject = "sub-real-offboarded"
    idp.email = "offboarded@example.test"
    idp.email_verified = True
    idp.name = "Offboarded User"
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    first_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        first_login = _start_login(first_client, idp)
        first_response = _callback(first_client, first_login["code"], first_login["query"]["state"])
        assert first_response.status_code == 302 and first_response.headers["location"] == "/portal"
        user_id = first_client.get("/api/v1/me").json()["data"]["user"]["id"]
        first_session_cookie = first_client.cookies.get("fsr_session")
    finally:
        first_client.close()

    session.expire_all()
    user = session.get(User, user_id)
    assert user.status == "active"
    user.status = "disabled"
    session.commit()
    assert _count_users(session) == before_total + 1

    # Existing session is invalid immediately after offboarding.
    check_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        check_client.cookies.set(
            "fsr_session", first_session_cookie, domain="testserver.local", path="/"
        )
        assert check_client.get("/api/v1/me").status_code == 401
    finally:
        check_client.close()

    second_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        second_login = _start_login(second_client, idp)
        second_response = _callback(second_client, second_login["code"], second_login["query"]["state"])
        _assert_failed_redirect(
            second_response,
            second_client,
            session,
            "OIDC_USER_DISABLED",
            secrets=(
                CLIENT_SECRET,
                OIDC_ACCESS_TOKEN_SENTINEL,
                idp.last_id_token,
                second_login["code"],
                idp.last_token_form["code_verifier"],
            ),
            caplog=caplog,
        )
    finally:
        second_client.close()
    session.expire_all()
    unchanged = session.get(User, user_id)
    assert unchanged.status == "disabled"
    assert unchanged.email == "offboarded@example.test"
    assert _count_users(session) == before_total + 1
    assert len(idp.token_requests) == 2


@pytest.mark.parametrize(
    "case,config_overrides,claim_overrides,email,expected_reason",
    [
        (
            "wrong-issuer",
            {},
            {"iss": "https://other-tenant.invalid"},
            "wrong.issuer@example.test",
            "OIDC_ID_TOKEN_ISSUER_MISMATCH",
        ),
        (
            "wrong-audience",
            {},
            {"aud": "another-tenant-client"},
            "wrong.audience@example.test",
            "OIDC_ID_TOKEN_AUDIENCE_MISMATCH",
        ),
        (
            "wrong-nonce",
            {},
            {"nonce": "nonce-from-another-login"},
            "wrong.nonce@example.test",
            "OIDC_ID_TOKEN_NONCE_MISMATCH",
        ),
        (
            "unverified-email",
            {},
            {"email_verified": False},
            "unverified@example.test",
            "OIDC_EMAIL_NOT_VERIFIED",
        ),
        (
            "disallowed-domain",
            {"oidc_allowed_domains": "example.test"},
            {},
            "outsider@untrusted.test",
            "OIDC_DOMAIN_NOT_ALLOWED",
        ),
    ],
)
def test_real_oidc_rejects_invalid_claims_tenant_and_domain(
    oidc_client,
    idp,
    monkeypatch,
    session,
    caplog,
    case,
    config_overrides,
    claim_overrides,
    email,
    expected_reason,
):
    configure_oidc(monkeypatch, idp, **config_overrides)
    idp.subject = f"sub-real-{case}"
    idp.email = email
    idp.email_verified = True
    idp.name = "Rejected User"
    idp.claim_overrides = dict(claim_overrides)
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    login = _start_login(oidc_client, idp)
    response = _callback(oidc_client, login["code"], login["query"]["state"])
    _assert_failed_redirect(
        response,
        oidc_client,
        session,
        expected_reason,
        secrets=(
            CLIENT_SECRET,
            OIDC_ACCESS_TOKEN_SENTINEL,
            idp.last_id_token,
            login["code"],
            idp.last_token_form.get("code_verifier", ""),
        ),
        caplog=caplog,
    )
    assert len(idp.token_requests) == 1
    assert idp.jwks_fetches == 1
    assert _count_users(session) == before_total
    assert _count_users(session, email.lower()) == 0


def test_real_oidc_rejects_account_bound_to_another_tenant(
    oidc_client, idp, monkeypatch, session, caplog
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="example.test")
    existing = User(
        id="usr_other_tenant_real",
        email="tenant.user@example.test",
        display_name="Other Tenant User",
        password_hash=None,
        status="active",
        roles=[],
        issuer="https://other-tenant.invalid",
        subject="sub-other-tenant",
        policy_version=1,
    )
    session.add(existing)
    session.commit()
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    idp.subject = "sub-current-tenant-attempt"
    idp.email = "tenant.user@example.test"
    idp.email_verified = True
    idp.name = "Current Tenant Attempt"
    login = _start_login(oidc_client, idp)
    response = _callback(oidc_client, login["code"], login["query"]["state"])
    _assert_failed_redirect(
        response,
        oidc_client,
        session,
        "OIDC_ACCOUNT_CONFLICT",
        secrets=(
            CLIENT_SECRET,
            OIDC_ACCESS_TOKEN_SENTINEL,
            idp.last_id_token,
            login["code"],
            idp.last_token_form.get("code_verifier", ""),
        ),
        caplog=caplog,
    )
    session.expire_all()
    unchanged = session.get(User, "usr_other_tenant_real")
    assert unchanged.issuer == "https://other-tenant.invalid"
    assert unchanged.subject == "sub-other-tenant"
    assert unchanged.email == "tenant.user@example.test"
    assert _count_users(session) == before_total
    assert _count_users(session, "tenant.user@example.test") == 1
    assert int(
        session.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.user_id == "usr_other_tenant_real")
        )
        or 0
    ) == 0


@pytest.mark.parametrize(
    "token_status,expected_retryable",
    [(400, False), (500, True)],
    ids=["token-400", "token-500"],
)
def test_real_oidc_token_endpoint_errors_are_clear_and_redacted(
    oidc_client,
    idp,
    monkeypatch,
    session,
    caplog,
    token_status,
    expected_retryable,
):
    configure_oidc(monkeypatch, idp, oidc_allowed_domains="example.test")
    idp.subject = f"sub-real-token-{token_status}"
    idp.email = f"token.error.{token_status}@example.test"
    idp.email_verified = True
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    login = _start_login(oidc_client, idp)
    leak_marker = f"upstream-error-body {CLIENT_SECRET} {OIDC_ACCESS_TOKEN_SENTINEL}"
    idp.token_status = token_status
    idp.token_error_body = json.dumps(
        {"error": "upstream_error", "error_description": leak_marker}
    ).encode("utf-8")
    response = _callback(oidc_client, login["code"], login["query"]["state"])
    _assert_failed_redirect(
        response,
        oidc_client,
        session,
        "OIDC_TOKEN_EXCHANGE_FAILED",
        secrets=(
            CLIENT_SECRET,
            OIDC_ACCESS_TOKEN_SENTINEL,
            "upstream-error-body",
            "upstream_error",
            login["code"],
            idp.last_token_form["code_verifier"],
        ),
        caplog=caplog,
    )
    assert len(idp.token_requests) == 1
    assert _count_users(session) == before_total
    assert _count_users(session, idp.email.lower()) == 0

    with pytest.raises(oidc.OIDCError) as exc_info:
        oidc.exchange_code("direct-token-error-code", "a" * 64, REDIRECT_URI)
    error = exc_info.value
    assert error.code == "OIDC_TOKEN_EXCHANGE_FAILED"
    assert error.status_code == 503
    assert error.retryable is expected_retryable
    assert CLIENT_SECRET not in str(error)
    assert "upstream-error-body" not in str(error)
    assert len(idp.token_requests) == 2
    assert CLIENT_SECRET not in caplog.text
    assert OIDC_ACCESS_TOKEN_SENTINEL not in caplog.text
    assert "upstream-error-body" not in caplog.text


@pytest.mark.parametrize(
    "discovery_status,expected_code,expected_retryable,malformed",
    [
        (500, "OIDC_DISCOVERY_FAILED", True, False),
        (200, "OIDC_DISCOVERY_INVALID", False, True),
    ],
    ids=["discovery-500", "discovery-malformed-json"],
)
def test_real_oidc_discovery_failures_are_explicit_and_safe(
    oidc_client,
    idp,
    monkeypatch,
    session,
    caplog,
    discovery_status,
    expected_code,
    expected_retryable,
    malformed,
):
    configure_oidc(monkeypatch, idp)
    idp.discovery_status = discovery_status
    if malformed:
        idp.discovery_content_type = "text/html"
        idp.discovery_body = (
            f"<html>broken discovery {CLIENT_SECRET} {OIDC_ACCESS_TOKEN_SENTINEL}</html>"
        ).encode("utf-8")
    else:
        idp.discovery_body = json.dumps(
            {
                "error": "discovery_error_body",
                "error_description": f"{CLIENT_SECRET} {OIDC_ACCESS_TOKEN_SENTINEL}",
            }
        ).encode("utf-8")
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    response = oidc_client.get("/api/v1/auth/oidc/start")
    assert response.status_code == 503, response.text
    error_body = response.json()["error"]
    assert error_body["code"] == expected_code
    assert error_body["retryable"] is expected_retryable
    assert idp.discovery_fetches == 1
    assert idp.token_requests == []
    assert idp.jwks_fetches == 0
    assert _count_users(session) == before_total
    assert "fsr_session=" not in "\n".join(response.headers.get_list("set-cookie"))
    for leaked in (
        CLIENT_SECRET,
        OIDC_ACCESS_TOKEN_SENTINEL,
        "discovery_error_body",
        "broken discovery",
        idp.issuer,
    ):
        assert leaked not in response.text
        assert leaked not in caplog.text


def test_real_oidc_token_timeout_is_redirected_without_provisioning(
    oidc_client, idp, monkeypatch, session, caplog
):
    configure_oidc(
        monkeypatch,
        idp,
        oidc_allowed_domains="example.test",
        oidc_http_timeout_seconds="0.2",
    )
    idp.subject = "sub-real-timeout"
    idp.email = "timeout.oidc@example.test"
    idp.email_verified = True
    before_total = _count_users(session)
    caplog.set_level(logging.INFO)

    login = _start_login(oidc_client, idp)
    idp.token_delay = 0.6
    response = _callback(oidc_client, login["code"], login["query"]["state"])
    _assert_failed_redirect(
        response,
        oidc_client,
        session,
        "OIDC_UPSTREAM_TIMEOUT",
        secrets=(
            CLIENT_SECRET,
            OIDC_ACCESS_TOKEN_SENTINEL,
            login["code"],
            idp.last_token_form["code_verifier"],
        ),
        caplog=caplog,
    )
    assert len(idp.token_requests) == 1
    assert _count_users(session) == before_total
    assert _count_users(session, "timeout.oidc@example.test") == 0
