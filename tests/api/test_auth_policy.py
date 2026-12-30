from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db as db_module
from app.db import utcnow
from app.models import AuditLog, Delivery, Evidence, InboxItem, Job, Post, SearchChunk, Source, Task, TaskHistory, User
from app.services.collect import apply_history_window

from .conftest import create_user_via_api


def test_unauthenticated_and_csrf_contract(backend, anon):
    response = anon.get("/api/v1/events")
    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "UNAUTHORIZED"
    assert "data" not in body
    assert "traceId" in body["error"]
    assert response.headers.get("X-Trace-Id") == body["error"]["traceId"]
    assert "白桦云" not in response.text

    bad = anon.post("/api/v1/auth/login", json={"email": "analyst@frontier.local", "password": "wrong-password"})
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

    login = anon.post("/api/v1/auth/login", json={"email": "analyst@frontier.local", "password": "demo1234!"})
    assert login.status_code == 200
    assert login.json()["data"]["csrfToken"]
    set_cookie = login.headers.get("set-cookie", "")
    assert "fsr_session=" in set_cookie and "HttpOnly" in set_cookie
    assert "fsr_csrf=" in set_cookie

    # No CSRF header -> write request is rejected before reaching the route.
    no_csrf = anon.post("/api/v1/search", json={"q": "云舟"})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_FAILED"
    # Reads still work with the cookie session.
    assert anon.get("/api/v1/events").status_code == 200
    # A mismatched double-submit token is also rejected.
    mismatch = anon.post("/api/v1/search", json={"q": "云舟"}, headers={"X-CSRF-Token": "not-the-cookie"})
    assert mismatch.status_code == 403


def test_login_audit_logout_providers_and_directory(analyst, anon, session, backend):
    session.expire_all()
    logs = session.scalars(select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.actor_id == "usr_analyst")).all()
    assert logs, "login must be audited"
    assert all("password" not in str(log.diff).lower() for log in logs)

    providers = anon.get("/api/v1/auth/providers")
    assert providers.status_code == 200
    assert providers.json()["data"]["local"] is True
    assert providers.json()["data"]["oidc"] is False

    oidc = analyst.get("/api/v1/auth/oidc/start")
    assert oidc.status_code == 503
    assert oidc.json()["error"]["code"] == "OIDC_DISABLED"
    sync = analyst.post("/api/v1/directory/sync", json={})
    assert sync.status_code == 503
    assert sync.json()["error"]["code"] == "DIRECTORY_NOT_CONFIGURED"

    logout = analyst.post("/api/v1/auth/logout", json={})
    assert logout.status_code == 200
    assert analyst.get("/api/v1/me").status_code == 401
    session.expire_all()
    assert session.scalar(select(AuditLog).where(AuditLog.action == "auth.logout", AuditLog.actor_id == "usr_analyst")) is not None


def test_cross_team_isolation_and_admin_no_restricted_access(backend, make_client):
    employee = make_client("employee@frontier.local")
    admin = make_client("admin@frontier.local")
    eng = make_client("eng@frontier.local")

    assert employee.get("/api/v1/events/evt-5").status_code == 404
    assert admin.get("/api/v1/events/evt-5").status_code == 404
    eng_detail = eng.get("/api/v1/events/evt-5")
    assert eng_detail.status_code == 200
    assert "芯片流片" in eng_detail.json()["data"]["event"]["title"]
    assert eng_detail.json()["data"]["event"]["classification"] == "restricted"

    for client in (employee, admin):
        events = client.get("/api/v1/events").json()["data"]
        assert "evt-5" not in [i["id"] for i in events["items"]]
        q = client.get("/api/v1/events", params={"q": "内部芯片"}).json()["data"]
        assert q["total"] == 0
        search = client.post("/api/v1/search", json={"q": "内部芯片流片"}).json()["data"]
        assert search["groups"]["events"]["total"] == 0
        assert search["groups"]["posts"]["total"] == 0
        sources = client.get("/api/v1/sources").json()["data"]
        assert "src-demo-eng" not in [s["id"] for s in sources["items"]]
        assert client.get("/api/v1/sources/src-demo-eng").status_code == 404
    assert admin.get("/api/v1/profiles/profile-product").status_code == 404
    assert employee.get("/api/v1/profiles/profile-product").status_code == 200

    employee_scope_trend = employee.get("/api/v1/trends", params={"scopeId": "project-eng-secret", "window": 7})
    assert employee_scope_trend.status_code == 404
    employee_trend = employee.get("/api/v1/trends", params={"window": 7}).json()["data"]
    all_event_ids = set()
    for topic in employee_trend["result"]["topics"]:
        all_event_ids.update(topic["eventIds"])
    assert "evt-5" not in all_event_ids

    answer = employee.post("/api/v1/answers", json={"question": "内部芯片流片进度如何？"})
    assert answer.status_code == 201
    data = answer.json()["data"]
    assert data["status"] == "insufficient_evidence"
    assert data["citations"] == []
    assert "芯片流片" not in data["shortAnswer"]

    admin_events = admin.get("/api/v1/events").json()["data"]
    assert "evt-5" not in [i["id"] for i in admin_events["items"]]
    admin_audit = admin.get("/api/v1/audit").json()["data"]
    assert admin_audit["total"] >= 1


def test_disable_user_revokes_session_cancels_jobs_and_reassigns_tasks(backend, admin, make_client, session):
    created = create_user_via_api(
        admin, "temp.worker@test.local", password="password123!", display_name="临时成员",
        memberships=[{"scopeId": "team-product", "role": "employee"}],
    )
    uid = created["id"]
    worker = make_client("temp.worker@test.local", "password123!")
    assert worker.get("/api/v1/me").json()["data"]["user"]["id"] == uid

    job = Job(kind="answer", status="queued", payload={"userId": uid}, scope_id="team-product", created_by=uid)
    other_job = Job(kind="answer", status="queued", payload={"other": True}, scope_id="team-product", created_by="usr_lead")
    task = Task(
        title="待转交任务", description="完成标准：测试", event_id="evt-1", event_revision_id="evr-1",
        scope_id="team-product", classification="internal", creator_id="usr_lead", assignee_id=uid,
        assignee_role="employee", due_at=utcnow() + timedelta(days=1), status="open", evidence_ids=[], version=1,
    )
    session.add_all([job, other_job, task])
    session.commit()
    job_id, other_job_id, task_id = job.id, other_job.id, task.id

    response = admin.post(f"/api/v1/users/{uid}/disable", json={})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "disabled"
    assert data["policyVersion"] == 2
    assert data["cancelledJobs"] >= 1
    assert data["reassignedTasks"] >= 1
    assert worker.get("/api/v1/me").status_code == 401
    assert TestClient(backend, raise_server_exceptions=False).post(
        "/api/v1/auth/login", json={"email": "temp.worker@test.local", "password": "password123!"}
    ).status_code == 401

    session.expire_all()
    assert session.get(Job, job_id).status == "cancelled"
    assert session.get(Job, other_job_id).status == "queued"
    task_row = session.get(Task, task_id)
    assert task_row.assignee_id is None
    assert task_row.version == 2
    histories = session.scalars(select(TaskHistory).where(TaskHistory.task_id == task_id)).all()
    assert any(h.action == "unassigned" for h in histories)
    assert session.scalar(select(AuditLog).where(AuditLog.action == "user.disable", AuditLog.object_id == uid)) is not None

    # Disabling again is idempotent and does not bump policyVersion again.
    again = admin.post(f"/api/v1/users/{uid}/disable", json={})
    assert again.status_code == 200
    assert again.json()["data"]["alreadyDisabled"] is True
    session.expire_all()
    assert session.get(User, uid).policy_version == 2


def test_last_admin_cannot_be_disabled_and_user_list_is_masked(admin):
    response = admin.post("/api/v1/users/usr_admin/disable", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LAST_ADMIN"
    users = admin.get("/api/v1/users").json()["data"]
    assert users["total"] >= 7
    serialized = str(users)
    assert "password_hash" not in serialized and "scrypt$" not in serialized and "pbkdf2_sha256$" not in serialized


def test_scope_member_management_role_guard_and_policy_version(admin, analyst, lead, employee, session):
    analyst_attempt = analyst.put("/api/v1/scopes/team-product/members/usr_employee", json={"role": "analyst"})
    assert analyst_attempt.status_code == 403
    self_admin = lead.put("/api/v1/scopes/team-product/members/usr_employee", json={"role": "admin"})
    assert self_admin.status_code == 403
    invalid = lead.put("/api/v1/scopes/team-product/members/usr_employee", json={"role": "superuser"})
    assert invalid.status_code == 422

    before = employee.get("/api/v1/me").json()["data"]["user"]
    changed = lead.put("/api/v1/scopes/team-product/members/usr_employee", json={"role": "analyst"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["data"]["role"] == "analyst"
    after = employee.get("/api/v1/me").json()["data"]["user"]
    assert after["policyVersion"] == before["policyVersion"] + 1
    # Role change takes effect on the existing session immediately.
    assert "analyst" in after["memberships"][0]["role"]

    company_attempt = lead.put("/api/v1/scopes/company/members/usr_employee", json={"role": "team_lead"})
    assert company_attempt.status_code == 403

    members = lead.get("/api/v1/scopes/team-product/members").json()["data"]
    assert members["total"] == 4
    # Admin remains a non-member of the product team and cannot read its restricted objects.
    assert admin.get("/api/v1/scopes/team-product/members").status_code == 200  # admin may inspect memberships for administration
    session.expire_all()
    assert session.get(User, "usr_employee").policy_version == after["policyVersion"]


def test_source_preview_is_dry_run_and_backfill_suppresses_delivery(analyst, session):
    session.expire_all()
    before = {
        "posts": session.query(Post).count(),
        "evidence": session.query(Evidence).count(),
        "chunks": session.query(SearchChunk).count(),
        "deliveries": session.query(Delivery).count(),
        "inbox": session.query(InboxItem).count(),
    }
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>Demo</title>
      <item><title>预览条目一</title><link>https://example.com/1</link><guid>p-1</guid><description>正文一</description><pubDate>Wed, 30 Dec 2026 01:00:00 GMT</pubDate></item>
      <item><title>预览条目二</title><link>https://example.com/2</link><guid>p-2</guid><description>正文二</description><pubDate>Wed, 30 Dec 2026 02:00:00 GMT</pubDate></item>
    </channel></rss>"""
    preview = analyst.post("/api/v1/sources/preview", json={"provider": "rss", "url": "https://example.com/feed.xml", "sample": rss})
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert data["dryRun"] is True and data["written"] == 0 and data["count"] == 2
    assert data["sample"][0]["title"] == "预览条目一"
    session.expire_all()
    after = {
        "posts": session.query(Post).count(),
        "evidence": session.query(Evidence).count(),
        "chunks": session.query(SearchChunk).count(),
        "deliveries": session.query(Delivery).count(),
        "inbox": session.query(InboxItem).count(),
    }
    assert after == before, "preview must not write posts, evidence, chunks, deliveries or inbox"

    invalid = analyst.post("/api/v1/sources/preview", json={"provider": "ftp", "url": "ftp://example.com"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "provider" in str(invalid.json()["error"]["fieldErrors"])

    now = utcnow()
    source = session.get(Source, "src-demo-manual")
    old_cursor = dict(source.cursor or {})
    old_ok = source.last_ok_at
    items = [
        {"title": "历史补采：近期条目", "url": "https://demo.frontier.local/backfill/1", "content": "历史补采正文一", "publishedAt": (now - timedelta(days=1)).isoformat()},
        {"title": "历史补采：过期条目", "url": "https://demo.frontier.local/backfill/2", "content": "过期正文", "publishedAt": (now - timedelta(days=20)).isoformat()},
    ]
    backfill = analyst.post("/api/v1/sources/src-demo-manual/backfills", json={"items": items, "days": 7, "limit": 100})
    assert backfill.status_code == 200, backfill.text
    result = backfill.json()["data"]
    assert result["created"] == 1
    assert result["skipped"] == 0
    assert result["suppressDelivery"] is True
    assert result["outsideWindow"] == 1
    session.expire_all()
    new_post = session.scalar(select(Post).where(Post.title == "历史补采：近期条目"))
    assert new_post is not None and new_post.is_historical is True
    assert session.scalar(select(SearchChunk).where(SearchChunk.object_type == "post", SearchChunk.object_id == new_post.id)) is not None
    assert session.query(Delivery).count() == before["deliveries"]
    assert session.query(InboxItem).count() == before["inbox"]
    refreshed = session.get(Source, "src-demo-manual")
    assert refreshed.last_ok_at == old_ok
    assert refreshed.cursor.get("lastBackfillAt")
    assert refreshed.cursor.get("lastRunAt") == old_cursor.get("lastRunAt")

    repeat = analyst.post("/api/v1/sources/src-demo-manual/backfills", json={"items": items, "days": 7, "limit": 100})
    assert repeat.status_code == 200
    assert repeat.json()["data"]["created"] == 0
    assert repeat.json()["data"]["skipped"] == 1
    session.expire_all()
    assert session.query(Post).filter(Post.title == "历史补采：近期条目").count() == 1


def test_apply_history_window_default_first_ingest_limits():
    now = utcnow()
    items = []
    for i in range(150):
        age = 1 if i < 120 else 20
        items.append({"title": f"item-{i}", "publishedAt": now - timedelta(days=age)})
    inside, outside = apply_history_window(items, now=now, days=7, limit=100)
    assert len(inside) == 100
    assert outside == 50
    assert all((item["publishedAt"] >= now - timedelta(days=7)) for item in inside)


def test_health_ready_and_optional_degradation(anon):
    health = anon.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert anon.get("/api/v1/health").status_code == 200
    ready = anon.get("/ready")
    assert ready.status_code == 200
    payload = ready.json()
    assert payload["checks"]["database"]["status"] == "ok"
    assert payload["checks"]["model"]["degraded"] is True
    assert payload["checks"]["model"]["mode"] == "offline-rules"
    assert anon.get("/api/v1/ready").status_code == 200
