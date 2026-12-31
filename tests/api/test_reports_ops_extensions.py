from __future__ import annotations

import json

from sqlalchemy import func, select

from app.db import utcnow
from app.models import (
    AnalysisRun,
    Backup,
    Delivery,
    Membership,
    Reading,
    ReportExport,
    ReportSchedule,
    ReportTemplate,
)
import app.routers.reports as reports_router


def test_templates_crud_permissions_default_sections_and_in_use_delete(
    admin, analyst, employee, auditor, session
):
    listed = analyst.get("/api/v1/templates")
    assert listed.status_code == 200
    listed_data = listed.json()["data"]
    assert listed_data["total"] >= 3
    for item in listed_data["items"]:
        for key in ("id", "name", "kind", "sections", "scopeId", "createdAt", "updatedAt"):
            assert key in item
    assert analyst.get("/api/v1/reports/templates").status_code == 200

    assert employee.post(
        "/api/v1/templates", json={"name": "越权模板", "scopeId": "team-product"}
    ).status_code == 403
    assert analyst.post(
        "/api/v1/templates", json={"name": "坏章节", "scopeId": "team-product", "sections": "not-a-list"}
    ).status_code == 422
    assert analyst.post(
        "/api/v1/templates", json={"name": "坏章节", "scopeId": "team-product", "sections": []}
    ).status_code == 422
    assert analyst.post(
        "/api/v1/templates", json={"name": "坏章节", "scopeId": "team-product", "sections": [123]}
    ).status_code == 422
    assert analyst.post(
        "/api/v1/templates", json={"name": "坏章节", "scopeId": "team-product", "sections": [{"key": "summary"}]}
    ).status_code == 422

    create_headers = {"Idempotency-Key": "tpl-create-risk-1"}
    template_body = {
        "name": "团队风险模板",
        "kind": "daily",
        "scopeId": "team-product",
        "sections": ["摘要", {"key": "risk", "title": "风险与反例"}, {"title": "来源"}],
    }
    created = analyst.post("/api/v1/templates", json=template_body, headers=create_headers)
    assert created.status_code == 201, created.text
    template = created.json()["data"]
    template_id = template["id"]
    assert template["name"] == "团队风险模板" and template["kind"] == "daily"
    assert template["scopeId"] == "team-product"
    assert template["sections"] == [
        {"key": "section-1", "title": "摘要"},
        {"key": "risk", "title": "风险与反例"},
        {"key": "section-3", "title": "来源"},
    ]
    assert template["createdAt"] and template["updatedAt"]
    replay = analyst.post("/api/v1/templates", json=template_body, headers=create_headers)
    assert replay.status_code == 201 and replay.json()["data"]["id"] == template_id
    session.expire_all()
    assert session.scalar(select(func.count(ReportTemplate.id)).where(ReportTemplate.name == "团队风险模板")) == 1

    admin_default = admin.post("/api/v1/templates", json={"name": "默认六章节模板", "scopeId": "company"})
    assert admin_default.status_code == 201, admin_default.text
    default_template = admin_default.json()["data"]
    assert default_template["kind"] == "weekly"
    assert [section["title"] for section in default_template["sections"]] == [
        "摘要", "关键变化", "影响与假设", "竞品对比", "待办", "来源与缺口",
    ]
    assert [section["key"] for section in default_template["sections"]] == [
        "summary", "changes", "impacts", "competitors", "actions", "sources",
    ]

    hidden_template = admin.post(
        "/api/v1/templates", json={"name": "工程团队模板", "scopeId": "team-engineering", "sections": ["摘要"]}
    )
    assert hidden_template.status_code == 201
    assert analyst.patch(
        f"/api/v1/templates/{hidden_template.json()['data']['id']}", json={"name": "越权修改"}
    ).status_code == 404

    assert employee.patch(
        f"/api/v1/templates/{template_id}", json={"name": "越权修改"}
    ).status_code == 403
    assert analyst.patch(f"/api/v1/templates/{template_id}", json={}).status_code == 422
    patched = analyst.patch(
        f"/api/v1/templates/{template_id}",
        json={
            "name": "团队风险模板（修订）",
            "kind": "monthly",
            "sections": [{"key": "summary", "title": "新摘要"}],
        },
    )
    assert patched.status_code == 200, patched.text
    patched_data = patched.json()["data"]
    assert patched_data["name"] == "团队风险模板（修订）"
    assert patched_data["kind"] == "monthly"
    assert patched_data["sections"] == [{"key": "summary", "title": "新摘要"}]
    assert patched_data["updatedAt"]

    in_use = admin.delete("/api/v1/templates/rtpl-weekly")
    assert in_use.status_code == 409
    assert in_use.json()["error"]["code"] == "TEMPLATE_IN_USE"
    session.expire_all()
    assert session.get(ReportTemplate, "rtpl-weekly") is not None
    assert employee.delete(f"/api/v1/templates/{template_id}").status_code == 403
    deleted = analyst.delete(f"/api/v1/templates/{template_id}")
    assert deleted.status_code == 200 and deleted.json()["data"]["deleted"] is True
    session.expire_all()
    assert session.get(ReportTemplate, template_id) is None
    assert analyst.delete(f"/api/v1/templates/{template_id}").status_code == 404
    for action in ("report.template.create", "report.template.update", "report.template.delete"):
        audit = auditor.get("/api/v1/audit", params={"action": action}).json()["data"]
        assert audit["total"] >= 1


def test_report_create_with_template_sections_and_input_refs(admin, analyst, session):
    template = analyst.post(
        "/api/v1/templates",
        json={
            "name": "日报模板",
            "kind": "daily",
            "scopeId": "team-product",
            "sections": [{"key": "summary", "title": "摘要"}, {"key": "risk", "title": "风险"}],
        },
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["data"]["id"]

    created = analyst.post(
        "/api/v1/reports",
        json={"title": "使用模板生成的日报", "scopeId": "team-product", "templateId": template_id},
    )
    assert created.status_code == 201, created.text
    report = created.json()["data"]
    assert report["templateId"] == template_id and report["kind"] == "daily"
    assert report["currentEdition"]["sections"] == [
        {"key": "summary", "title": "摘要", "body": ""},
        {"key": "risk", "title": "风险", "body": ""},
    ]
    assert report["currentEdition"]["inputRefs"] == []

    overridden = analyst.post(
        "/api/v1/reports",
        json={
            "title": "显式章节覆盖模板",
            "kind": "weekly",
            "scopeId": "team-product",
            "templateId": template_id,
            "sections": [{"key": "custom", "title": "自定义", "body": "正文"}],
            "inputRefs": ["evt-1", "evd-1"],
        },
    )
    assert overridden.status_code == 201, overridden.text
    data = overridden.json()["data"]
    assert data["kind"] == "weekly"
    assert data["currentEdition"]["sections"] == [{"key": "custom", "title": "自定义", "body": "正文"}]
    assert data["currentEdition"]["inputRefs"] == [
        {"type": "event", "id": "evt-1"},
        {"type": "evidence", "id": "evd-1"},
    ]

    assert analyst.post(
        "/api/v1/reports",
        json={"title": "坏章节类型", "scopeId": "team-product", "sections": "not-a-list"},
    ).status_code == 422
    assert analyst.post(
        "/api/v1/reports",
        json={
            "title": "坏章节条目",
            "scopeId": "team-product",
            "sections": [{"title": "摘要", "body": "正文"}],
        },
    ).status_code == 201
    too_many = [{"key": f"s{i}", "title": f"章节{i}", "body": "正文"} for i in range(101)]
    assert analyst.post(
        "/api/v1/reports", json={"title": "章节过多", "scopeId": "team-product", "sections": too_many}
    ).status_code == 422
    assert analyst.post(
        "/api/v1/reports",
        json={"title": "坏 key", "scopeId": "team-product", "sections": [{"key": 123, "title": "摘要"}]},
    ).status_code == 422

    hidden = admin.post(
        "/api/v1/templates", json={"name": "工程模板", "scopeId": "team-engineering"}
    )
    assert hidden.status_code == 201
    hidden_id = hidden.json()["data"]["id"]
    assert analyst.post(
        "/api/v1/reports",
        json={"title": "越权模板", "scopeId": "team-product", "templateId": hidden_id},
    ).status_code == 404
    assert analyst.post(
        "/api/v1/reports",
        json={"title": "不存在模板", "scopeId": "team-product", "templateId": "rtpl-does-not-exist"},
    ).status_code == 404
    assert analyst.get("/api/v1/me").status_code == 200


def test_schedule_patch_delete_permissions_and_list_fields(
    analyst, reviewer, employee, admin, auditor, session
):
    created = analyst.post(
        "/api/v1/schedules",
        json={"reportId": "rpt-demo-published", "cadence": "weekly", "timezone": "Asia/Shanghai"},
    )
    assert created.status_code == 201, created.text
    schedule = created.json()["data"]
    schedule_id = schedule["id"]
    assert schedule["reportTitle"] == "产品团队周报：推理成本观察"
    for key in (
        "id", "reportId", "reportTitle", "enabled", "cadence", "timezone",
        "nextRunAt", "lastRunAt", "windowKey", "scopeId", "createdAt", "updatedAt",
    ):
        assert key in schedule

    listed = analyst.get("/api/v1/schedules")
    assert listed.status_code == 200
    all_items = listed.json()["data"]["items"]
    assert all_items and all(item.get("reportTitle") for item in all_items)
    filtered = analyst.get("/api/v1/schedules", params={"reportId": "rpt-demo-published"}).json()["data"]
    item = next(entry for entry in filtered["items"] if entry["id"] == schedule_id)
    assert item["reportTitle"] == "产品团队周报：推理成本观察"
    assert item["enabled"] is True and item["cadence"] == "weekly" and item["timezone"] == "Asia/Shanghai"
    for key in ("nextRunAt", "lastRunAt", "windowKey"):
        assert key in item

    assert employee.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": False}
    ).status_code == 403
    assert admin.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": False}
    ).status_code in (403, 404)
    assert analyst.patch(
        f"/api/v1/schedules/{schedule_id}", json={"cadence": "hourly"}
    ).status_code == 422
    assert analyst.patch(
        f"/api/v1/schedules/{schedule_id}", json={"timezone": "Not/AZone"}
    ).status_code == 422
    assert analyst.patch(f"/api/v1/schedules/{schedule_id}", json={}).status_code == 422

    patch_headers = {"Idempotency-Key": "schedule-patch-1"}
    patch_body = {"enabled": False, "cadence": "daily", "timezone": "Asia/Tokyo"}
    patched = analyst.patch(
        f"/api/v1/schedules/{schedule_id}", json=patch_body, headers=patch_headers
    )
    assert patched.status_code == 200, patched.text
    patched_data = patched.json()["data"]
    assert patched_data["id"] == schedule_id
    assert patched_data["enabled"] is False
    assert patched_data["cadence"] == "daily" and patched_data["timezone"] == "Asia/Tokyo"
    assert patched_data["reportTitle"] == "产品团队周报：推理成本观察"
    replay = analyst.patch(
        f"/api/v1/schedules/{schedule_id}", json=patch_body, headers=patch_headers
    )
    assert replay.status_code == 200 and replay.json()["data"]["cadence"] == "daily"
    session.expire_all()
    row = session.get(ReportSchedule, schedule_id)
    assert row.enabled is False and row.cadence == "daily" and row.timezone == "Asia/Tokyo"

    reviewer_patch = reviewer.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": True}
    )
    assert reviewer_patch.status_code == 200 and reviewer_patch.json()["data"]["enabled"] is True

    assert employee.delete(f"/api/v1/schedules/{schedule_id}").status_code == 403
    assert admin.delete(f"/api/v1/schedules/{schedule_id}").status_code in (403, 404)
    deleted = analyst.delete(f"/api/v1/schedules/{schedule_id}")
    assert deleted.status_code == 200 and deleted.json()["data"]["deleted"] is True
    session.expire_all()
    assert session.get(ReportSchedule, schedule_id) is None
    assert analyst.delete(f"/api/v1/schedules/{schedule_id}").status_code == 404
    assert auditor.get(
        "/api/v1/audit", params={"action": "report.schedule.delete"}
    ).json()["data"]["total"] >= 1
    assert auditor.get(
        "/api/v1/audit", params={"action": "report.schedule.update"}
    ).json()["data"]["total"] >= 1


def test_export_html_pdf_history_validation_and_revocation(
    admin, analyst, reviewer, employee, eng, auditor, session, monkeypatch
):
    script = "<script>alert('xss')</script>"
    created = analyst.post(
        "/api/v1/reports",
        json={
            "title": f"安全报告 <b>{script}</b>",
            "scopeId": "team-product",
            "sections": [
                {
                    "key": "summary",
                    "title": "<i>摘要</i>",
                    "body": f"正文 {script} & <img src=x onerror=alert(1)>",
                }
            ],
            "inputRefs": ["evt-1"],
        },
    )
    assert created.status_code == 201, created.text
    edition_id = created.json()["data"]["currentEditionId"]

    html_export = analyst.post(
        "/api/v1/exports", json={"editionId": edition_id, "format": "html"}
    )
    assert html_export.status_code == 201, html_export.text
    html_data = html_export.json()["data"]
    assert html_data["format"] == "html" and html_data["filename"].endswith(".html")
    assert "产品与商业团队/internal/v1/" in html_data["watermark"]
    assert "analyst@frontier.local" in html_data["watermark"]
    html_export_id = html_data["id"]

    download = analyst.get(f"/api/v1/exports/{html_export_id}/download")
    assert download.status_code == 200, download.text
    assert "text/html" in download.headers.get("content-type", "")
    disposition = download.headers.get("content-disposition", "")
    assert disposition.startswith("attachment;") and ".html" in disposition
    html_text = download.text
    assert html_text.startswith("<!doctype html>")
    assert "&lt;script&gt;" in html_text and "<script>alert" not in html_text
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_text
    assert "&lt;i&gt;摘要&lt;/i&gt;" in html_text
    assert "产品与商业团队" in html_text and "internal" in html_text
    assert "v1" in html_text and "analyst@frontier.local" in html_text
    assert "水印：" in html_text
    assert "http://" not in html_text and "https://" not in html_text

    history = analyst.get("/api/v1/exports", params={"editionId": edition_id})
    assert history.status_code == 200
    history_items = history.json()["data"]["items"]
    entry = next(item for item in history_items if item["id"] == html_export_id)
    for key in ("id", "editionId", "format", "fileName", "watermark", "createdAt", "createdById", "status"):
        assert key in entry
    assert entry["editionId"] == edition_id and entry["format"] == "html"
    assert entry["fileName"].endswith(".html") and entry["createdById"] == "usr_analyst"
    assert entry["watermark"] == html_data["watermark"] and entry["createdAt"]
    employee_history = employee.get("/api/v1/exports", params={"editionId": edition_id})
    assert any(item["id"] == html_export_id for item in employee_history.json()["data"]["items"])

    restricted = eng.post(
        "/api/v1/reports",
        json={
            "title": "受限项目内部报告",
            "scopeId": "project-eng-secret",
            "sections": [{"key": "summary", "title": "摘要", "body": "PROJECT_SECRET_BODY"}],
        },
    )
    assert restricted.status_code == 201, restricted.text
    restricted_edition = restricted.json()["data"]["currentEditionId"]
    restricted_export = eng.post(
        "/api/v1/exports", json={"editionId": restricted_edition, "format": "html"}
    )
    assert restricted_export.status_code == 201, restricted_export.text
    restricted_export_id = restricted_export.json()["data"]["id"]
    for outsider in (analyst, employee, admin):
        response = outsider.get("/api/v1/exports", params={"editionId": restricted_edition})
        assert response.status_code == 200
        assert response.json()["data"]["items"] == []
        assert "PROJECT_SECRET_BODY" not in response.text
    assert any(
        item["id"] == restricted_export_id
        for item in eng.get("/api/v1/exports", params={"editionId": restricted_edition}).json()["data"]["items"]
    )
    assert analyst.get(f"/api/v1/exports/{restricted_export_id}/download").status_code in (403, 404)

    assert analyst.post(
        "/api/v1/exports", json={"editionId": edition_id, "format": "docx"}
    ).status_code == 422
    uppercase = analyst.post(
        "/api/v1/exports", json={"editionId": edition_id, "format": "CSV"}
    )
    assert uppercase.status_code == 201 and uppercase.json()["data"]["format"] == "csv"
    limited = analyst.get("/api/v1/exports", params={"editionId": edition_id, "limit": 1})
    assert limited.status_code == 200 and len(limited.json()["data"]["items"]) == 1
    assert analyst.get("/api/v1/exports", params={"limit": 0}).status_code == 422

    captured_html = []

    def fake_pdf(html_text: str) -> bytes:
        captured_html.append(html_text)
        return b"%PDF-1.7\nfake pdf bytes"

    monkeypatch.setattr(reports_router, "_render_pdf", fake_pdf)
    pdf_export = analyst.post(
        "/api/v1/exports", json={"editionId": edition_id, "format": "pdf"}
    )
    assert pdf_export.status_code == 201, pdf_export.text
    pdf_data = pdf_export.json()["data"]
    assert pdf_data["format"] == "pdf" and pdf_data["filename"].endswith(".pdf")
    assert "产品与商业团队/internal/v1/" in pdf_data["watermark"]
    pdf_export_id = pdf_data["id"]
    pdf_download = analyst.get(f"/api/v1/exports/{pdf_export_id}/download")
    assert pdf_download.status_code == 200, pdf_download.text
    assert pdf_download.headers.get("content-type", "").startswith("application/pdf")
    assert pdf_download.headers.get("content-disposition", "").find(".pdf") >= 0
    assert pdf_download.content.startswith(b"%PDF-1.7")
    assert captured_html and captured_html[0].startswith("<!doctype html>")
    assert "&lt;script&gt;" in captured_html[0]
    session.expire_all()
    pdf_row = session.get(ReportExport, pdf_export_id)
    assert pdf_row is not None
    assert pdf_row.format == "pdf" and pdf_row.filename.endswith(".pdf")
    assert pdf_row.watermark == pdf_data["watermark"]
    assert pdf_row.scope_id == "team-product" and pdf_row.classification == "internal"

    monkeypatch.setattr(
        reports_router,
        "_render_pdf",
        lambda html_text: (_ for _ in ()).throw(RuntimeError("chromium unavailable")),
    )
    failed_export = analyst.post(
        "/api/v1/exports", json={"editionId": edition_id, "format": "pdf"}
    )
    assert failed_export.status_code == 201, failed_export.text
    failed_download = analyst.get(
        f"/api/v1/exports/{failed_export.json()['data']['id']}/download"
    )
    assert failed_download.status_code == 503
    assert failed_download.json()["error"]["code"] == "PDF_RENDERER_UNAVAILABLE"
    assert failed_download.headers.get("content-type", "").startswith("application/json")

    audit = admin.get("/api/v1/audit", params={"action": "report.export"}).json()["data"]
    assert audit["total"] >= 4
    audit_text = json.dumps(audit, ensure_ascii=False)
    assert "xss" not in audit_text and "PROJECT_SECRET_BODY" not in audit_text

    session.expire_all()
    membership = session.scalar(
        select(Membership).where(
            Membership.user_id == "usr_analyst", Membership.scope_id == "team-product"
        )
    )
    session.delete(membership)
    session.commit()
    assert analyst.get(f"/api/v1/exports/{html_export_id}/download").status_code in (403, 404)
    assert analyst.get(f"/api/v1/exports/{pdf_export_id}/download").status_code in (403, 404)
    assert analyst.get(f"/api/v1/exports/{html_export_id}/download").status_code != 200


def test_delete_me_history_only_self_idempotent(analyst, employee, auditor, session):
    assert analyst.put("/api/v1/me/reading/evt-1", json={"readRev": 1}).status_code == 200
    assert employee.put("/api/v1/me/reading/evt-1", json={"readRev": 1}).status_code == 200
    session.expire_all()
    analyst_count = int(
        session.scalar(select(func.count(Reading.id)).where(Reading.user_id == "usr_analyst")) or 0
    )
    employee_count = int(
        session.scalar(select(func.count(Reading.id)).where(Reading.user_id == "usr_employee")) or 0
    )
    assert analyst_count >= 2 and employee_count >= 1

    cleared = analyst.delete("/api/v1/me/history")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["data"]["deleted"] == analyst_count
    session.expire_all()
    assert session.scalar(select(func.count(Reading.id)).where(Reading.user_id == "usr_analyst")) == 0
    assert session.scalar(select(func.count(Reading.id)).where(Reading.user_id == "usr_employee")) == employee_count
    assert analyst.get("/api/v1/me/history").json()["data"] == {"items": [], "total": 0}
    assert employee.get("/api/v1/me/history").json()["data"]["total"] >= 1
    assert employee.get("/api/v1/events/evt-1").status_code == 200
    me = analyst.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["data"]["history"] == []

    again = analyst.delete("/api/v1/me/history")
    assert again.status_code == 200 and again.json()["data"]["deleted"] == 0
    audit = auditor.get("/api/v1/audit", params={"action": "me.history.delete"}).json()["data"]
    assert audit["total"] >= 2
    audit_text = json.dumps(audit, ensure_ascii=False)
    assert "evt-" not in audit_text and "PRIVATE" not in audit_text


def test_ops_deliveries_metrics_prometheus_permissions_redaction_and_filters(
    admin, auditor, analyst, employee, session
):
    secret_webhook = "https://hooks.example/secret-webhook-token-999?token=abc123"
    failed_delivery = Delivery(
        delivery_key="ops-test-failed",
        rule_id="rule-demo-price",
        channel_id="chn-external-sample",
        recipient_user_id="usr_analyst",
        event_id="evt-1",
        mode="event",
        kind="alert",
        state="failed",
        reason={"webhook": secret_webhook},
        attempt_count=3,
        last_error=f"POST {secret_webhook} failed; Authorization: Bearer supersecrettoken",
        payload={"webhook": secret_webhook, "title": "PRIVATE_DELIVERY_BODY"},
    )
    delivered_delivery = Delivery(
        delivery_key="ops-test-delivered",
        channel_id="chn-inapp-product",
        recipient_user_id="usr_employee",
        event_id="evt-1",
        mode="event",
        kind="alert",
        state="delivered",
        attempt_count=1,
        delivered_at=utcnow(),
        payload={"title": "DELIVERED_PRIVATE_BODY"},
    )
    retry_delivery = Delivery(
        delivery_key="ops-test-retry",
        channel_id="chn-inapp-product",
        recipient_user_id="usr_employee",
        state="retry_wait",
        attempt_count=2,
        last_error="timeout " + "request failed " * 30,
        payload={},
    )
    dead_delivery = Delivery(
        delivery_key="ops-test-dead",
        channel_id="chn-external-sample",
        state="dead",
        attempt_count=5,
        last_error="webhook secret-token-999 invalid",
        payload={},
    )
    session.add_all([failed_delivery, delivered_delivery, retry_delivery, dead_delivery])
    session.commit()
    failed_id = failed_delivery.id
    delivered_id = delivered_delivery.id
    retry_id = retry_delivery.id
    dead_id = dead_delivery.id

    for client in (employee, analyst):
        assert client.get("/api/v1/ops/deliveries").status_code == 403
        assert client.get("/api/v1/ops/metrics").status_code == 403
        assert client.get("/api/v1/ops/metrics/prometheus").status_code == 403

    for client in (admin, auditor):
        response = client.get("/api/v1/ops/deliveries")
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        ids = {item["id"] for item in data["items"]}
        assert failed_id in ids and retry_id in ids and dead_id in ids
        assert delivered_id not in ids
        assert all(
            item["state"] in {"failed", "retry_wait", "dead", "unknown"} for item in data["items"]
        )
        body_text = response.text
        for secret in (
            "hooks.example", "secret-webhook-token-999", "abc123", "supersecrettoken",
            "PRIVATE_DELIVERY_BODY", "DELIVERED_PRIVATE_BODY",
        ):
            assert secret not in body_text
        failed_item = next(item for item in data["items"] if item["id"] == failed_id)
        for key in (
            "id", "state", "kind", "mode", "targetKey", "channelId", "recipientUserId",
            "eventId", "attemptCount", "lastError", "nextAttemptAt", "createdAt",
            "updatedAt", "deliveredAt",
        ):
            assert key in failed_item
        assert failed_item["state"] == "failed" and failed_item["attemptCount"] == 3
        assert failed_item["lastError"]
        for secret in ("http", "hooks.example", "abc123", "supersecrettoken", "webhook", "secret", "token"):
            assert secret not in failed_item["lastError"].lower()
        assert "webhook" not in failed_item["targetKey"].lower()
        retry_item = next(item for item in data["items"] if item["id"] == retry_id)
        assert retry_item["lastError"].startswith("timeout ")
        assert len(retry_item["lastError"]) <= 200 and retry_item["lastError"].endswith("…")

        only_delivered = client.get("/api/v1/ops/deliveries", params={"state": "delivered"})
        delivered_ids = {item["id"] for item in only_delivered.json()["data"]["items"]}
        assert delivered_id in delivered_ids and failed_id not in delivered_ids
        combined = client.get("/api/v1/ops/deliveries", params={"state": "failed,unknown"})
        combined_ids = {item["id"] for item in combined.json()["data"]["items"]}
        assert failed_id in combined_ids and retry_id not in combined_ids
        limited = client.get("/api/v1/ops/deliveries", params={"limit": 1})
        assert limited.status_code == 200 and len(limited.json()["data"]["items"]) <= 1
        assert client.get("/api/v1/ops/deliveries", params={"limit": 0}).status_code == 422

    metrics_response = admin.get("/api/v1/ops/metrics")
    assert metrics_response.status_code == 200, metrics_response.text
    metrics = metrics_response.json()["data"]
    assert metrics["counts"]["events"] >= 5 and metrics["events"] == metrics["counts"]["events"]
    assert metrics["posts"] == metrics["counts"]["posts"]
    assert metrics["sources"]["total"] >= 1
    assert "active" in metrics["sources"] and "error" in metrics["sources"]
    assert metrics["sources"]["lastSuccessfulSource"]["id"]
    assert metrics["lastSuccessfulSource"]["id"] == metrics["sources"]["lastSuccessfulSource"]["id"]
    assert metrics["deliveriesByState"]["failed"] >= 1
    assert metrics["deliveries"]["failed"] >= 1 and metrics["deliveries"]["total"] >= 4
    assert metrics["jobsByState"]["succeeded"] >= 1
    assert metrics["audits"]["recent"] >= 1 and metrics["auditsRecent"] >= 1
    assert "tokens" in metrics["modelUsageToday"] and "costUsd" in metrics["modelUsageToday"]
    assert metrics["budgetStatus"]["budgetUsd"] > 0
    assert metrics["queue"] is None and metrics["degraded"] is True
    assert metrics["degradedReasons"]
    assert "total" in metrics["backups"] and "backups" in metrics["counts"]
    for secret in ("hooks.example", "abc123", "PRIVATE_DELIVERY_BODY", "DELIVERED_PRIVATE_BODY"):
        assert secret not in metrics_response.text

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
            tokens_in=100,
            tokens_out=50,
            cost_usd=1.5,
            latency_ms=10,
            created_by="usr_analyst",
        )
    )
    session.add(
        Backup(
            id="bak-ops-metrics-test",
            filename="x.json",
            status="completed",
            size_bytes=1,
            checksum="sha256:x",
            manifest={},
        )
    )
    session.commit()
    updated = admin.get("/api/v1/ops/metrics").json()["data"]
    assert updated["modelUsageToday"]["tokens"] >= 150
    assert updated["modelUsageToday"]["costUsd"] >= 1.5
    assert updated["modelTokensToday"] >= 150 and updated["modelCostUsdToday"] >= 1.5
    assert updated["budgetStatus"]["usedUsd"] >= 1.5
    assert updated["backups"]["total"] >= 1 and updated["counts"]["backups"] >= 1

    prometheus = auditor.get("/api/v1/ops/metrics/prometheus")
    assert prometheus.status_code == 200, prometheus.text
    content_type = prometheus.headers.get("content-type", "")
    assert content_type.startswith("text/plain")
    assert "version=0.0.4" in content_type
    prom_text = prometheus.text
    for expected in (
        "fsr_events_total ",
        "fsr_posts_total ",
        "fsr_sources_total ",
        "fsr_sources_error ",
        'fsr_deliveries{state="failed"} ',
        'fsr_jobs{status="succeeded"} ',
        "fsr_model_cost_usd_today ",
        "fsr_model_tokens_today ",
        "fsr_budget_paused ",
        "fsr_queue_degraded 1",
    ):
        assert expected in prom_text
    cost_line = next(
        line for line in prom_text.splitlines() if line.startswith("fsr_model_cost_usd_today ")
    )
    assert float(cost_line.split()[-1]) >= 1.5
    for line in prom_text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        assert len(parts) == 2
        float(parts[1])
    for secret in ("hooks.example", "abc123", "PRIVATE_DELIVERY_BODY"):
        assert secret not in prom_text
