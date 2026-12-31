from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import db as db_module
from app import security
from app.config import reset_settings_cache
from app.db import utcnow
from app.models import (
    AnalysisRun,
    AppSetting,
    AuditLog,
    Channel,
    Delivery,
    Post,
    ReportExport,
    User,
)
from app.seed import ensure_default_company, run_seed


def _fresh_session_factory(tmp_path: Path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'fresh-rework.sqlite3'}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
        future=True,
    )
    db_module.Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(db_module, "SessionLocal", factory)
    return factory


def test_default_admin_requires_explicit_password_even_when_allowed(tmp_path, monkeypatch):
    factory = _fresh_session_factory(tmp_path, monkeypatch)
    monkeypatch.setenv("FSR_ALLOW_DEFAULT_ADMIN", "1")
    monkeypatch.setenv("FSR_ADMIN_PASSWORD", "")
    monkeypatch.setenv("FSR_ADMIN_EMAIL", "admin@frontier.local")
    monkeypatch.setenv("FSR_DEMO_DATA", "0")
    reset_settings_cache()

    summary = run_seed()
    assert summary["demoSeeded"] is False
    assert summary["adminCreated"] is False
    with factory() as session:
        assert session.scalar(select(User).where(User.email == "admin@frontier.local")) is None

    # An existing non-admin account must not be silently promoted without an explicit password.
    with factory() as session:
        ensure_default_company(session)
        session.add(
            User(
                id="usr_existing_default",
                email="admin@frontier.local",
                display_name="Existing",
                password_hash="not-used",
                status="disabled",
                roles=[],
            )
        )
        session.commit()
    summary_again = run_seed()
    assert summary_again["adminCreated"] is False
    with factory() as session:
        existing = session.scalar(select(User).where(User.email == "admin@frontier.local"))
        assert existing.roles == [] and existing.status == "disabled"


def test_run_seed_demo_data_requires_env_or_database_policy(tmp_path, monkeypatch):
    factory = _fresh_session_factory(tmp_path, monkeypatch)
    monkeypatch.setenv("FSR_ALLOW_DEFAULT_ADMIN", "0")
    monkeypatch.setenv("FSR_ADMIN_PASSWORD", "")
    monkeypatch.setenv("FSR_DEMO_DATA", "0")
    reset_settings_cache()

    off = run_seed()
    assert off["demoSeeded"] is False
    with factory() as session:
        assert session.scalar(select(User).where(User.email == "analyst@frontier.local")) is None

    with factory() as session:
        session.add(AppSetting(key="features", value={"demoData": True}))
        session.commit()
    on = run_seed()
    assert on["demoSeeded"] is True
    with factory() as session:
        assert session.scalar(select(User).where(User.email == "analyst@frontier.local")) is not None

    # Rebuild explicitly for a clean environment-seeded DB.
    env_engine = create_engine(
        f"sqlite:///{tmp_path / 'env-seed.sqlite3'}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
        future=True,
    )
    db_module.Base.metadata.create_all(bind=env_engine)
    env_factory = sessionmaker(bind=env_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(db_module, "SessionLocal", env_factory)
    monkeypatch.setenv("FSR_DEMO_DATA", "1")
    reset_settings_cache()
    env_summary = run_seed()
    assert env_summary["demoSeeded"] is True
    with env_factory() as session:
        assert session.scalar(select(User).where(User.email == "analyst@frontier.local")) is not None


def test_session_token_hash_uses_secret_key_and_rotation_invalidates(session, monkeypatch):
    monkeypatch.setenv("FSR_SECRET_KEY", "rework-secret-one")
    reset_settings_cache()
    user = session.get(User, "usr_analyst")
    row, raw_token = security.create_session(session, user)
    expected = hmac.new(b"rework-secret-one", raw_token.encode("utf-8"), hashlib.sha256).hexdigest()
    assert row.token_hash == expected
    assert row.token_hash != hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert security.lookup_session(session, raw_token)[0].id == row.id

    monkeypatch.setenv("FSR_SECRET_KEY", "rework-secret-two")
    reset_settings_cache()
    assert security.lookup_session(session, raw_token) is None


def test_idempotency_middleware_replays_same_body_and_rejects_reused_key(admin, session):
    body = {
        "email": "idem.rework@test.local",
        "password": "password123!",
        "displayName": "幂等用户",
        "roles": [],
        "memberships": [],
    }
    headers = {"Idempotency-Key": "rework-users-key-1"}
    first = admin.post("/api/v1/users", json=body, headers=headers)
    assert first.status_code == 201, first.text
    first_id = first.json()["data"]["id"]
    replay = admin.post("/api/v1/users", json=body, headers=headers)
    assert replay.status_code == 201, replay.text
    assert replay.json()["data"]["id"] == first_id
    assert replay.headers.get("Idempotency-Replayed") == "true"
    session.expire_all()
    assert session.scalar(select(User).where(User.email == body["email"])) is not None
    assert session.query(User).filter(User.email == body["email"]).count() == 1

    conflict = admin.post(
        "/api/v1/users",
        json={**body, "displayName": "不同请求体"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert "traceback" not in conflict.text.lower()

    invalid = admin.post(
        "/api/v1/users",
        json={**body, "email": "idem.error@test.local", "password": "short"},
        headers={"Idempotency-Key": "rework-error-key"},
    )
    assert invalid.status_code == 422
    corrected = admin.post(
        "/api/v1/users",
        json={**body, "email": "idem.error@test.local"},
        headers={"Idempotency-Key": "rework-error-key"},
    )
    assert corrected.status_code == 201, corrected.text


def test_admin_policies_remove_public_registration_and_redact_model_settings(admin):
    configured = admin.post(
        "/api/v1/admin/models",
        json={
            "name": "模型配置",
            "provider": "openai-compatible",
            "modelName": "gateway-model",
            "apiKeyRef": "vault://llm/should-not-leak",
            "enabled": True,
        },
    )
    assert configured.status_code == 201, configured.text
    policies = admin.get("/api/v1/admin/policies")
    assert policies.status_code == 200
    data = policies.json()["data"]
    assert "allowPublicRegistration" not in data["settings"]["features"]
    assert data["effective"]["features"]["publicRegistrationSupported"] is False
    assert "vault://llm/should-not-leak" not in policies.text
    rejected = admin.patch(
        "/api/v1/admin/policies",
        json={"key": "features", "value": {"demoData": False, "allowPublicRegistration": True}},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"
    assert any(item["field"] == "allowPublicRegistration" for item in rejected.json()["error"]["fieldErrors"])
    after = admin.get("/api/v1/admin/policies").json()["data"]["settings"]
    assert "allowPublicRegistration" not in after["features"]


def test_model_budget_reads_db_policy_before_environment(admin, session, monkeypatch):
    monkeypatch.setenv("FSR_MODEL_DAILY_BUDGET_USD", "10")
    reset_settings_cache()
    initial = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert initial["budgetUsd"] == 10.0

    patched = admin.patch("/api/v1/admin/policies", json={"key": "model_budget", "value": {"dailyBudgetUsd": 5}})
    assert patched.status_code == 200, patched.text
    overridden = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert overridden["budgetUsd"] == 5.0

    session.add(
        AnalysisRun(
            task="answer",
            scope_id="company",
            classification="internal",
            input_refs=[],
            model="offline-rules",
            prompt_rev="v1",
            status="succeeded",
            validation={},
            output={},
            cost_usd=4.0,
            created_by="usr_analyst",
        )
    )
    session.commit()
    warning = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert warning["ratio"] == 0.8 and warning["warning"] is True and warning["paused"] is False
    session.add(
        AnalysisRun(
            task="answer",
            scope_id="company",
            classification="internal",
            input_refs=[],
            model="offline-rules",
            prompt_rev="v1",
            status="succeeded",
            validation={},
            output={},
            cost_usd=1.0,
            created_by="usr_analyst",
        )
    )
    session.commit()
    paused = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert paused["paused"] is True and paused["nonEssentialAnalysisAllowed"] is False


def test_external_delivery_requires_runtime_policy_and_environment(admin, session, monkeypatch):
    channel = session.get(Channel, "chn-external-sample")
    channel.enabled = True
    channel.approved = True
    session.commit()
    assert admin.patch(
        "/api/v1/admin/policies",
        json={"key": "outbound", "value": {"externalDeliveryEnabled": True}},
    ).status_code == 200

    env_off = admin.post("/api/v1/admin/channels/chn-external-sample/test", json={})
    assert env_off.status_code == 503
    assert env_off.json()["error"]["code"] == "EXTERNAL_DELIVERY_DISABLED"
    assert env_off.json()["error"]["policyEnabled"] is True
    assert env_off.json()["error"]["envEnabled"] is False
    assert "mock_delivered" not in env_off.text

    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "1")
    reset_settings_cache()
    assert admin.patch(
        "/api/v1/admin/policies",
        json={"key": "outbound", "value": {"externalDeliveryEnabled": False}},
    ).status_code == 200
    policy_off = admin.post("/api/v1/admin/channels/chn-external-sample/test", json={})
    assert policy_off.status_code == 503
    assert policy_off.json()["error"]["code"] == "EXTERNAL_DELIVERY_DISABLED"
    assert policy_off.json()["error"]["policyEnabled"] is False
    assert policy_off.json()["error"]["envEnabled"] is True

    assert admin.patch(
        "/api/v1/admin/policies",
        json={"key": "outbound", "value": {"externalDeliveryEnabled": True}},
    ).status_code == 200
    no_adapter = admin.post("/api/v1/admin/channels/chn-external-sample/test", json={})
    assert no_adapter.status_code == 503
    assert no_adapter.json()["error"]["code"] == "EXTERNAL_ADAPTER_NOT_CONFIGURED"
    assert "receipt" not in no_adapter.text and "delivered" not in no_adapter.text.lower()


def test_worker_external_delivery_respects_policy_gate(admin, session, monkeypatch):
    channel = session.get(Channel, "chn-external-sample")
    channel.enabled = True
    channel.approved = True
    delivery_one = Delivery(
        delivery_key="rework-ext-policy-off",
        channel_id="chn-external-sample",
        recipient_user_id="usr_analyst",
        event_id="evt-1",
        event_revision_id="evr-1",
        mode="event",
        kind="alert",
        state="pending",
    )
    session.add(delivery_one)
    session.commit()
    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "1")
    reset_settings_cache()

    from workers.jobs import deliver_pending

    first = deliver_pending(limit=100, now=utcnow())
    assert first["failed"] >= 1
    session.expire_all()
    row_one = session.get(Delivery, delivery_one.id)
    assert row_one.state == "failed" and row_one.last_error == "external_delivery_not_enabled"

    assert admin.patch(
        "/api/v1/admin/policies",
        json={"key": "outbound", "value": {"externalDeliveryEnabled": True}},
    ).status_code == 200
    delivery_two = Delivery(
        delivery_key="rework-ext-adapter-missing",
        channel_id="chn-external-sample",
        recipient_user_id="usr_analyst",
        event_id="evt-1",
        event_revision_id="evr-1",
        mode="event",
        kind="alert",
        state="pending",
    )
    session.add(delivery_two)
    session.commit()
    second = deliver_pending(limit=100, now=utcnow())
    assert second["failed"] >= 1
    session.expire_all()
    row_two = session.get(Delivery, delivery_two.id)
    assert row_two.state == "failed" and row_two.last_error == "external_adapter_not_configured"
    assert row_two.delivered_at is None


def test_cookie_secure_follows_policy_and_production_environment(backend, admin, monkeypatch):
    monkeypatch.setenv("FSR_ENV", "production")
    reset_settings_cache()
    secure_client = TestClient(backend, base_url="https://testserver", raise_server_exceptions=False)
    try:
        login = secure_client.post(
            "/api/v1/auth/login",
            json={"email": "analyst@frontier.local", "password": "demo1234!"},
        )
        assert login.status_code == 200, login.text
        cookies = login.headers.get_list("set-cookie")
        for name in ("fsr_session=", "fsr_csrf="):
            value = next(item for item in cookies if item.startswith(name))
            assert "Secure" in value
        csrf = login.json()["data"]["csrfToken"]
        secure_client.headers.update({"X-CSRF-Token": csrf})
        logout = secure_client.post("/api/v1/auth/logout", json={})
        assert logout.status_code == 200
        deleted = logout.headers.get_list("set-cookie")
        for name in ("fsr_session=", "fsr_csrf="):
            value = next(item for item in deleted if item.startswith(name))
            assert "Secure" in value
    finally:
        secure_client.close()

    assert admin.patch(
        "/api/v1/admin/policies",
        json={"key": "security", "value": {"sessionCookieSecureInProduction": False}},
    ).status_code == 200
    plain_client = TestClient(backend, base_url="https://testserver", raise_server_exceptions=False)
    try:
        login = plain_client.post(
            "/api/v1/auth/login",
            json={"email": "analyst@frontier.local", "password": "demo1234!"},
        )
        assert login.status_code == 200, login.text
        cookies = login.headers.get_list("set-cookie")
        for name in ("fsr_session=", "fsr_csrf="):
            value = next(item for item in cookies if item.startswith(name))
            assert "Secure" not in value
    finally:
        plain_client.close()


def test_worker_maintenance_uses_database_retention_policy(admin, session, monkeypatch):
    now = utcnow()
    old_audit = AuditLog(
        actor_id="usr_admin",
        action="test.retention.old",
        object_type="test",
        object_id="old-audit",
        result="ok",
        diff={},
        created_at=now - timedelta(days=5),
    )
    old_export = ReportExport(
        edition_id="rpe-demo-pub-1",
        format="markdown",
        user_id="usr_admin",
        scope_id="team-product",
        classification="internal",
        filename="old-export.md",
        created_at=now - timedelta(days=5),
    )
    old_post = Post(
        source_id="src-demo-rss",
        scope_id="company",
        classification="internal",
        external_id="retention-old-post",
        canonical_url="https://example.com/retention-old",
        dedupe_key="retention-old-dedupe",
        language="zh",
        title="旧的无引用原文",
        content="old content",
        content_level="excerpt",
        summary="old",
        fingerprint="old-fingerprint",
        current_rev=1,
        status="active",
        created_at=now - timedelta(days=5),
    )
    session.add_all([old_audit, old_export, old_post])
    session.commit()
    old_audit_id, old_export_id, old_post_id = old_audit.id, old_export.id, old_post.id

    assert admin.patch(
        "/api/v1/admin/policies",
        json={
            "settings": {
                "retention": {"postDays": 1, "auditDays": 2, "exportDays": 3}
            }
        },
    ).status_code == 200
    monkeypatch.setenv("FSR_RETENTION_POST_DAYS", "999")
    monkeypatch.setenv("FSR_RETENTION_AUDIT_DAYS", "999")
    monkeypatch.setenv("FSR_RETENTION_EXPORT_DAYS", "999")
    monkeypatch.setenv("FSR_RETENTION_DAYS", "999")

    from workers.jobs import maintenance

    result = maintenance(now=now)
    assert result["status"] == "ok"
    assert result["policiesDays"]["postDays"] == 1
    assert result["policiesDays"]["auditDays"] == 2
    assert result["policiesDays"]["exportDays"] == 3
    assert result["deleted"]["posts"] >= 1
    assert result["deleted"]["auditLogs"] >= 1
    assert result["deleted"]["reportExports"] >= 1
    session.expire_all()
    assert session.get(AuditLog, old_audit_id) is None
    assert session.get(ReportExport, old_export_id) is None
    assert session.get(Post, old_post_id) is None


def test_worker_maintenance_retention_env_fallback(backend, monkeypatch):
    monkeypatch.setenv("FSR_RETENTION_POST_DAYS", "11")
    monkeypatch.setenv("FSR_RETENTION_AUDIT_DAYS", "22")
    monkeypatch.setenv("FSR_RETENTION_EXPORT_DAYS", "33")
    from workers.jobs import maintenance

    result = maintenance(now=utcnow())
    assert result["status"] == "ok"
    assert result["policiesDays"]["postDays"] == 11
    assert result["policiesDays"]["auditDays"] == 22
    assert result["policiesDays"]["exportDays"] == 33
