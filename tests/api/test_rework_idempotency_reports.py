from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import select

from app import main as main_module
from app.db import utcnow
from app.idempotency import policy_token, request_operation
from app.models import IdempotencyKey, Report, ReportEdition, User
from app.security import hash_body
from app.seed import run_seed


def test_answer_idempotency_replay_reauthorizes_after_membership_removed(analyst, lead, session):
    body = {"question": "云舟推理 API 价格调整有什么变化？"}
    headers = {"Idempotency-Key": "rework-answer-revoke-1"}
    first = analyst.post("/api/v1/answers", json=body, headers=headers)
    assert first.status_code == 201, first.text
    first_data = first.json()["data"]
    old_answer_id = first_data["id"]
    old_short_answer = first_data["shortAnswer"]
    assert old_short_answer and "证据不足" not in old_short_answer

    removed = lead.delete("/api/v1/scopes/team-product/members/usr_analyst")
    assert removed.status_code == 200, removed.text
    assert removed.json()["data"]["removed"] >= 1
    session.expire_all()
    assert int(session.get(User, "usr_analyst").policy_version) >= 2

    threads = analyst.get("/api/v1/threads")
    assert threads.status_code == 200
    assert threads.json()["data"]["total"] == 0

    replay = analyst.post("/api/v1/answers", json=body, headers=headers)
    assert replay.status_code in (201, 404), replay.text
    assert old_short_answer not in replay.text
    if replay.status_code == 201:
        assert replay.json()["data"]["id"] != old_answer_id
        assert replay.headers.get("Idempotency-Replayed") != "true"


def test_concurrent_report_idempotency_creates_one_resource(make_client, session):
    clients = [make_client("analyst@frontier.local") for _ in range(5)]
    body = {
        "title": "并发幂等报告",
        "scopeId": "team-product",
        "sections": [{"title": "摘要", "body": "同一幂等键只应创建一个报告。"}],
    }
    headers = {"Idempotency-Key": "rework-concurrent-report-1"}
    barrier = threading.Barrier(len(clients))

    def call(client):
        barrier.wait(timeout=15)
        response = client.post("/api/v1/reports", json=body, headers=headers)
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        results = list(pool.map(call, clients))

    statuses = [status for status, _ in results]
    assert 500 not in statuses
    assert all(status in (201, 409) for status in statuses)
    created = [payload["data"] for status, payload in results if status == 201]
    assert created, results
    ids = {item["id"] for item in created}
    assert len(ids) == 1, ids
    for status, payload in results:
        if status == 409:
            assert payload["error"]["code"] == "IDEMPOTENCY_REQUEST_IN_PROGRESS"
            assert payload["error"]["retryable"] is True
        else:
            assert payload["data"]["id"] in ids

    session.expire_all()
    rows = session.scalars(select(Report).where(Report.title == body["title"])).all()
    assert len(rows) == 1
    assert session.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.key == headers["Idempotency-Key"],
            IdempotencyKey.response_code == 201,
        )
    ) is not None

    conflict = clients[0].post(
        "/api/v1/reports",
        json={**body, "title": "同键不同请求体"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_idempotency_in_progress_returns_409_retryable(admin, session, monkeypatch):
    monkeypatch.setattr(main_module, "WAIT_SECONDS", 0.2)
    monkeypatch.setattr(main_module, "POLL_SECONDS", 0.02)
    key = "rework-pending-report-1"
    body = {"title": "处理中的报告", "scopeId": "team-product"}
    owner = session.get(User, "usr_admin")
    operation = request_operation("POST", "/api/v1/reports", policy_token(session, owner))
    session.add(
        IdempotencyKey(
            user_id=owner.id,
            operation=operation,
            key=key,
            body_hash=hash_body(body),
            response_code=0,
            response={},
            expires_at=utcnow() + timedelta(hours=1),
        )
    )
    session.commit()

    response = admin.post("/api/v1/reports", json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "IDEMPOTENCY_REQUEST_IN_PROGRESS"
    assert response.json()["error"]["retryable"] is True
    assert "traceback" not in response.text.lower()


def test_report_old_edition_metadata_hides_current_secret_title(eng, analyst, session):
    now = utcnow()
    report = Report(
        id="report-title-leak-rework",
        title="CURRENT-SECRET-TITLE",
        kind="weekly",
        scope_id="company",
        classification="internal",
        owner_id="usr_analyst",
        status="published",
        current_edition_id="edition-title-current",
        cutoff=now,
    )
    old = ReportEdition(
        id="edition-title-old",
        report_id=report.id,
        rev=1,
        title="旧版可见标题",
        sections=[{"key": "summary", "title": "摘要", "body": "OLD_VISIBLE_BODY"}],
        input_refs=[],
        status="superseded",
        author_id="usr_analyst",
        approver_id="usr_reviewer",
        audience_scope_id="company",
        audience_classification="internal",
        published_at=now - timedelta(days=2),
        merged_into_edition_id="edition-title-current",
        version=2,
    )
    current = ReportEdition(
        id="edition-title-current",
        report_id=report.id,
        rev=2,
        title="CURRENT-SECRET-TITLE",
        sections=[{"key": "summary", "title": "摘要", "body": "CURRENT_SECRET_BODY"}],
        input_refs=[],
        status="published",
        author_id="usr_analyst",
        approver_id="usr_reviewer",
        audience_scope_id="team-product",
        audience_classification="internal",
        published_at=now,
        version=2,
    )
    session.add_all([report, old, current])
    session.commit()

    detail = eng.get(
        "/api/v1/reports/report-title-leak-rework",
        params={"editionId": "edition-title-old"},
    )
    assert detail.status_code == 200, detail.text
    assert "CURRENT-SECRET-TITLE" not in detail.text
    assert "CURRENT_SECRET_BODY" not in detail.text
    data = detail.json()["data"]
    assert data["title"] == "旧版可见标题"
    assert data["status"] == "superseded"
    assert data["cutoff"] is None
    assert data["currentEdition"] is None
    assert data["currentEditionId"] is None
    assert [edition["id"] for edition in data["editions"]] == ["edition-title-old"]
    assert data["scopeId"] == "company" and data["classification"] == "internal"

    listing = eng.get("/api/v1/reports", params={"scopeId": "company", "status": "superseded"})
    assert listing.status_code == 200, listing.text
    assert "CURRENT-SECRET-TITLE" not in listing.text
    items = listing.json()["data"]["items"]
    item = next((entry for entry in items if entry["id"] == "report-title-leak-rework"), None)
    assert item is not None, items
    assert item["title"] == "旧版可见标题"
    assert item["status"] == "superseded"
    assert item["currentEditionId"] is None

    current_view = analyst.get("/api/v1/reports/report-title-leak-rework")
    assert current_view.status_code == 200, current_view.text
    assert current_view.json()["data"]["title"] == "CURRENT-SECRET-TITLE"
    assert current_view.json()["data"]["currentEditionId"] == "edition-title-current"


def test_default_admin_existing_account_updates_password_roles_and_status(
    backend, anon, session
):
    admin = session.get(User, "usr_admin")
    admin.status = "disabled"
    admin.roles = []
    admin.policy_version = 1
    session.commit()

    summary = run_seed(
        allow_default_admin=True,
        admin_password="Rework-Strong-Pass-2026!",
    )
    assert summary["adminCreated"] is True
    session.expire_all()
    admin = session.get(User, "usr_admin")
    assert admin.status == "active"
    assert "admin" in (admin.roles or [])
    assert int(admin.policy_version) >= 2

    new_login = anon.post(
        "/api/v1/auth/login",
        json={"email": "admin@frontier.local", "password": "Rework-Strong-Pass-2026!"},
    )
    assert new_login.status_code == 200, new_login.text
    old_login = anon.post(
        "/api/v1/auth/login",
        json={"email": "admin@frontier.local", "password": "demo1234!"},
    )
    assert old_login.status_code == 401
