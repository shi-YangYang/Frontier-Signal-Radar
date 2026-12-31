from __future__ import annotations

import json
import os

from sqlalchemy import select

from app.db import utcnow
from app.models import AnalysisRun, AuditLog, Backup, Job, Membership, RestoreDrill


def _run(cost=0.0, scope_id="company", created_by="usr_analyst"):
    return AnalysisRun(
        task="answer", scope_id=scope_id, classification="internal", input_refs=[], model="offline-rules",
        prompt_rev="v1", status="succeeded", validation={}, output={}, tokens_in=100, tokens_out=50,
        cost_usd=cost, latency_ms=10, created_by=created_by,
    )


def test_admin_models_channels_policies_and_audit_redaction(admin, auditor, analyst, employee, session):
    models = admin.get("/api/v1/admin/models")
    assert models.status_code == 200
    model_data = models.json()["data"]
    assert model_data["degraded"] is True and model_data["configured"] is False
    assert model_data["runtimeModel"] == "offline-rules"
    assert any(m["id"] == "offline-rules" for m in model_data["models"])
    assert "未配置" in model_data["degradedReason"]

    plaintext = admin.post("/api/v1/admin/models", json={"name": "明文", "provider": "openai", "modelName": "gpt-x", "apiKey": "sk-plain-secret"})
    assert plaintext.status_code == 422
    assert plaintext.json()["error"]["code"] == "PLAINTEXT_SECRET_REJECTED"
    assert "sk-plain-secret" not in plaintext.text
    configured = admin.post("/api/v1/admin/models", json={"name": "企业网关", "provider": "openai-compatible", "modelName": "gateway-1", "apiKeyRef": "vault://llm/prod/key-ABCD", "enabled": True, "makeDefault": True})
    assert configured.status_code == 201, configured.text
    assert configured.json()["data"]["apiKeyRefMasked"] == "****ABCD"
    assert "vault://llm/prod/key-ABCD" not in configured.text
    assert configured.json()["data"]["configured"] is True
    listed_models = admin.get("/api/v1/admin/models")
    assert "vault://llm/prod/key-ABCD" not in listed_models.text
    assert any(m["apiKeyRefMasked"] == "****ABCD" for m in listed_models.json()["data"]["models"])
    # The configured reference does not pretend the external executor is running; Q&A stays explicit offline.
    assert listed_models.json()["data"]["runtimeModel"] == "offline-rules"

    channel = admin.post("/api/v1/admin/channels", json={
        "kind": "webhook", "name": "测试外部渠道", "scopeId": "company",
        "config": {"webhook": "https://hooks.example/secret-token-123", "note": "演示"},
        "credentialRef": "cred-very-secret-9876",
    })
    assert channel.status_code == 201, channel.text
    ch = channel.json()["data"]
    assert ch["enabled"] is False and ch["approved"] is False and ch["external"] is True
    assert ch["config"]["webhook"] == "[redacted]"
    assert ch["credentialRefMasked"] == "****9876"
    for secret in ("secret-token-123", "cred-very-secret-9876"):
        assert secret not in channel.text
        assert secret not in admin.get("/api/v1/admin/channels").text
    ch_id = ch["id"]
    blocked_test = admin.post(f"/api/v1/admin/channels/{ch_id}/test", json={})
    assert blocked_test.status_code == 403 and blocked_test.json()["error"]["code"] == "CHANNEL_NOT_APPROVED"
    inapp_test = admin.post("/api/v1/admin/channels/chn-inapp-product/test", json={})
    assert inapp_test.status_code == 200
    receipt = inapp_test.json()["data"]
    assert receipt["mock"] is True and receipt["noExternalRequest"] is True and receipt["receipt"]["state"] == "delivered"

    policies = admin.patch("/api/v1/admin/policies", json={"settings": {
        "retention": {"postDays": 90, "auditDays": 365},
        "model_budget": {"dailyBudgetUsd": 12.5},
        "outbound": {"externalDeliveryEnabled": False},
    }})
    assert policies.status_code == 200, policies.text
    settings = policies.json()["data"]["settings"]
    assert settings["retention"]["postDays"] == 90
    assert settings["model_budget"]["dailyBudgetUsd"] == 12.5
    assert settings["outbound"]["externalDeliveryEnabled"] is False
    single = admin.patch("/api/v1/admin/policies", json={"key": "features", "value": {"demoData": True}})
    assert single.status_code == 200
    assert single.json()["data"]["settings"]["features"]["demoData"] is True
    assert employee.patch("/api/v1/admin/policies", json={"key": "retention", "value": {}}).status_code == 403
    assert employee.get("/api/v1/admin/policies").status_code == 403

    # Report body content must not leak into audit diffs.
    marker = "PRIVATE_BODY_MARKER_42"
    secret = "sk-audit-should-not-appear"
    report = analyst.post("/api/v1/reports", json={"title": "审计脱敏测试", "scopeId": "team-product", "sections": [{"title": "摘要", "body": f"{marker} {secret}"}]})
    assert report.status_code == 201, report.text
    logs = auditor.get("/api/v1/audit", params={"action": "admin.channel.create"}).json()["data"]
    assert logs["total"] >= 1
    audit_text = json.dumps(logs, ensure_ascii=False)
    assert "secret-token-123" not in audit_text and "cred-very-secret-9876" not in audit_text
    report_logs = auditor.get("/api/v1/audit", params={"action": "report.create"}).json()["data"]
    report_audit_text = json.dumps(report_logs, ensure_ascii=False)
    assert marker not in report_audit_text and secret not in report_audit_text
    assert "sections" not in report_audit_text
    # Even historical/raw-looking audit rows are sanitized on read.
    session.add(AuditLog(action="test.raw.secret", object_type="test", object_id="raw", diff={"body": "RAW_BODY_LEAK", "token": "RAW_TOKEN_LEAK", "safe": "ok"}))
    session.commit()
    raw_log = admin.get("/api/v1/audit", params={"action": "test.raw.secret"}).json()["data"]["items"][0]
    assert raw_log["diff"]["body"] == "[redacted]" and raw_log["diff"]["token"] == "[redacted]"
    assert raw_log["diff"]["safe"] == "ok"
    assert employee.get("/api/v1/audit").status_code == 403
    # Auditor can read audit but cannot modify policies/channels/models.
    assert auditor.get("/api/v1/audit").status_code == 200
    assert auditor.patch("/api/v1/admin/policies", json={"key": "retention", "value": {}}).status_code == 403


def test_usage_budget_thresholds_small_team_hiding_and_answer_pause(admin, auditor, analyst, employee, session):
    usage = admin.get("/api/v1/usage")
    assert usage.status_code == 200
    data = usage.json()["data"]
    teams = {t["scopeId"]: t for t in data["teams"]}
    assert teams["team-product"]["memberCount"] == 4 and teams["team-product"]["hidden"] is True
    assert teams["team-product"]["usage"] is None
    assert teams["team-engineering"]["hidden"] is True
    assert "5" in data["hiddenRule"]
    assert employee.get("/api/v1/usage").status_code == 403

    session.add(_run(cost=16.0))
    session.commit()
    at_eighty = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert at_eighty["budgetUsd"] == 20.0 and at_eighty["usedUsd"] == 16.0
    assert at_eighty["warning"] is True and at_eighty["paused"] is False
    assert at_eighty["nonEssentialAnalysisAllowed"] is True
    assert analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"}).status_code == 201

    session.add(_run(cost=4.5))
    session.commit()
    at_hundred = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert at_hundred["paused"] is True and at_hundred["ratio"] > 1.0
    paused = analyst.post("/api/v1/answers", json={"question": "今天的最新变化总结？"})
    assert paused.status_code == 503
    assert paused.json()["error"]["code"] == "MODEL_BUDGET_EXHAUSTED"
    assert paused.json()["error"]["retryable"] is True
    # Keyword search and manual reporting remain available when analysis is paused.
    assert analyst.post("/api/v1/search", json={"q": "云舟"}).status_code == 200
    assert analyst.post("/api/v1/reports", json={"title": "预算暂停时的人工报告", "scopeId": "team-product"}).status_code == 201
    assert auditor.get("/api/v1/usage").status_code == 200

    # Reaching five active team members unlocks aggregated (non-individual) team usage.
    session.add(Membership(user_id="usr_eng", scope_id="team-product", role="employee"))
    session.add(_run(cost=1.25, scope_id="team-product"))
    session.commit()
    after_members = admin.get("/api/v1/usage").json()["data"]
    product = next(t for t in after_members["teams"] if t["scopeId"] == "team-product")
    assert product["memberCount"] == 5 and product["hidden"] is False
    assert product["usage"]["calls"] >= 1 and product["usage"]["costUsd"] >= 1.25
    assert "userId" not in json.dumps(product)
    # Budget policy override changes the denominator for future checks.
    admin.patch("/api/v1/admin/policies", json={"key": "model_budget", "value": {"dailyBudgetUsd": 50}})
    relaxed = admin.get("/api/v1/usage").json()["data"]["budgetStatus"]
    assert relaxed["budgetUsd"] == 50.0 and relaxed["warning"] is False and relaxed["paused"] is False


def test_ops_health_backups_restore_drills_jobs_and_metrics(admin, auditor, analyst, employee, session):
    health = auditor.get("/api/v1/ops/health")
    assert health.status_code == 200, health.text
    h = health.json()["data"]
    assert h["checks"]["database"]["status"] == "ok"
    assert h["checks"]["model"]["degraded"] is True
    assert "queue" in h["checks"] and "jobs" in h
    assert h["status"] in ("ok", "degraded")
    assert any("模型未配置" in r for r in h["degradedReasons"])
    assert analyst.get("/api/v1/ops/health").status_code == 403

    backup = auditor.post("/api/v1/backups", json={})
    assert backup.status_code == 201, backup.text
    b = backup.json()["data"]
    assert b["status"] == "completed" and b["checksum"].startswith("sha256:")
    assert b["sizeBytes"] > 0 and b["manifest"]["schemaVersion"] == "001"
    assert b["manifest"]["tables"]["users"] >= 7
    assert b["manifest"]["fileWritten"] is True and b["manifest"]["manifestPath"]
    assert os.path.exists(b["manifest"]["manifestPath"])
    backup_id = b["id"]
    backups = admin.get("/api/v1/backups").json()["data"]
    assert any(x["id"] == backup_id for x in backups["items"])
    assert analyst.get("/api/v1/backups").status_code == 403

    drill = auditor.post("/api/v1/restore-drills", json={"backupId": backup_id})
    assert drill.status_code == 201, drill.text
    d = drill.json()["data"]
    assert d["status"] == "completed" and d["backupId"] == backup_id
    assert d["checks"]["destructive"] is False and d["checks"]["productionDataOverwritten"] is False
    assert all(c["passed"] for c in d["checks"]["checklist"])
    assert admin.get("/api/v1/restore-drills").json()["data"]["total"] >= 1
    assert admin.post("/api/v1/restore-drills", json={"backupId": "missing-backup"}).status_code == 404

    assert auditor.get("/api/v1/audit", params={"action": "backup.create"}).json()["data"]["total"] >= 1
    assert auditor.get("/api/v1/audit", params={"action": "restore_drill.create"}).json()["data"]["total"] >= 1

    jobs = admin.get("/api/v1/jobs").json()["data"]
    assert any(j["id"] == "job-demo-seed" for j in jobs["items"])
    assert employee.get("/api/v1/jobs").status_code == 403
    assert analyst.get("/api/v1/jobs/job-demo-seed").status_code == 404
    assert admin.get("/api/v1/jobs/job-demo-seed").status_code == 200
    assert admin.post("/api/v1/jobs/job-demo-seed/cancel", json={}).status_code == 409
    queued = Job(kind="answer", status="queued", payload={}, scope_id="team-product", created_by="usr_analyst")
    session.add(queued)
    session.commit()
    qid = queued.id
    assert analyst.get(f"/api/v1/jobs/{qid}").json()["data"]["status"] == "queued"
    cancelled = analyst.post(f"/api/v1/jobs/{qid}/cancel", json={})
    assert cancelled.status_code == 200 and cancelled.json()["data"]["status"] == "cancelled"
    session.expire_all()
    assert session.get(Job, qid).status == "cancelled"
    assert auditor.get("/api/v1/audit", params={"action": "job.cancel"}).json()["data"]["total"] >= 1

    metrics = admin.get("/api/v1/ops/metrics")
    assert metrics.status_code == 200
    m = metrics.json()["data"]
    assert m["counts"]["users"] >= 7 and m["counts"]["events"] >= 5
    assert m["jobsByState"]["succeeded"] >= 1 and "deliveriesByState" in m
    assert employee.get("/api/v1/ops/metrics").status_code == 403

    # Restore drills never overwrite data: event count and users remain intact after the drill.
    session.expire_all()
    assert session.query(RestoreDrill).count() >= 1
    assert session.query(Backup).count() >= 1
    assert admin.get("/api/v1/events").json()["data"]["total"] >= 4


def test_review_list_permissions_and_rejection_keeps_event_unchanged(employee, reviewer, admin):
    created = employee.post("/api/v1/events/evt-1/corrections", json={"kind": "fact_error", "description": "待复核的描述", "evidenceId": "evd-1"})
    assert created.status_code == 201
    review_id = created.json()["data"]["reviewId"]
    assert employee.get("/api/v1/reviews").status_code == 403
    listing = reviewer.get("/api/v1/reviews", params={"kind": "correction", "status": "pending"})
    assert listing.status_code == 200
    assert any(item["id"] == review_id for item in listing.json()["data"]["items"])
    assert admin.get("/api/v1/reviews").status_code == 200
    no_reason = reviewer.post(f"/api/v1/reviews/{review_id}/decision", json={"decision": "rejected"})
    assert no_reason.status_code == 422
    rejected = reviewer.post(f"/api/v1/reviews/{review_id}/decision", json={"decision": "rejected", "reason": "证据不足以支持该纠错"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "rejected"
    detail = employee.get("/api/v1/events/evt-1").json()["data"]
    assert detail["event"]["verification"] == "verified" and detail["event"]["currentRev"] == 1


def test_restore_drill_verifies_backup_artifact_integrity(admin, auditor, backend):
    from app.services import backup as backup_service
    from workers.jobs import run_restore_drill

    assert backup_service.backup_file_path("../outside.json") is None
    assert backup_service.backup_file_path("nested/outside.json") is None

    backup_response = auditor.post("/api/v1/backups", json={})
    assert backup_response.status_code == 201, backup_response.text
    backup = backup_response.json()["data"]
    backup_id = backup["id"]
    artifact_path = backup["manifest"]["manifestPath"]
    assert os.path.isfile(artifact_path)
    original = open(artifact_path, "rb").read()

    intact = auditor.post("/api/v1/restore-drills", json={"backupId": backup_id})
    assert intact.status_code == 201, intact.text
    intact_data = intact.json()["data"]
    assert intact_data["status"] == "completed"
    assert intact_data["checks"]["mode"] == "artifact_verification"
    assert intact_data["checks"]["artifactOk"] is True
    assert intact_data["checks"]["artifactFilePresent"] is True
    assert intact_data["checks"]["productionDataOverwritten"] is False
    assert all(item["passed"] for item in intact_data["checks"]["checklist"])
    assert any(item["item"] == "文件 SHA-256 与记录一致" and item["passed"] for item in intact_data["checks"]["checklist"])

    worker_ok = run_restore_drill(backup_id)
    assert worker_ok["status"] == "completed" and worker_ok["artifactVerified"] is True
    assert worker_ok["checks"]["artifactOk"] is True
    assert worker_ok["checks"]["isolatedRestoreExecuted"] is False
    assert worker_ok["checks"]["dataOverwritten"] is False

    with open(artifact_path, "wb") as handle:
        handle.write(original + b"\nTAMPERED")
    tampered = auditor.post("/api/v1/restore-drills", json={"backupId": backup_id})
    assert tampered.status_code == 201, tampered.text
    tampered_data = tampered.json()["data"]
    assert tampered_data["status"] == "failed"
    assert tampered_data["checks"]["artifactOk"] is False
    failed_items = {item["item"] for item in tampered_data["checks"]["checklist"] if not item["passed"]}
    assert "文件大小与记录一致" in failed_items
    assert "文件 SHA-256 与记录一致" in failed_items
    assert tampered_data["checks"]["productionDataOverwritten"] is False
    worker_bad = run_restore_drill(backup_id)
    assert worker_bad["status"] == "failed" and worker_bad["artifactVerified"] is False
    assert worker_bad["checks"]["reason"] == "backup_artifact_invalid"

    with open(artifact_path, "wb") as handle:
        handle.write(original)
    restored = auditor.post("/api/v1/restore-drills", json={"backupId": backup_id})
    assert restored.json()["data"]["status"] == "completed"

    os.remove(artifact_path)
    missing = auditor.post("/api/v1/restore-drills", json={"backupId": backup_id})
    assert missing.status_code == 201, missing.text
    missing_data = missing.json()["data"]
    assert missing_data["status"] == "failed"
    assert missing_data["checks"]["artifactFilePresent"] is False
    assert missing_data["checks"]["artifactOk"] is False
    worker_missing = run_restore_drill(backup_id)
    assert worker_missing["status"] == "failed" and worker_missing["artifactVerified"] is False


def test_backup_write_failure_is_not_reported_as_completed(auditor, session, monkeypatch):
    from app.routers import governance as governance_router

    def fail_makedirs(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(governance_router.os, "makedirs", fail_makedirs)
    response = auditor.post("/api/v1/backups", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "BACKUP_WRITE_FAILED"

    session.expire_all()
    row = session.scalar(select(Backup).order_by(Backup.created_at.desc(), Backup.id.desc()).limit(1))
    assert row is not None and row.status == "failed"
    assert row.manifest.get("fileWritten") is False and row.manifest.get("manifestPath") is None
    audit = session.scalar(
        select(AuditLog)
        .where(AuditLog.action == "backup.create")
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    )
    assert audit is not None and audit.result == "failed"
    admin_backups = auditor.get("/api/v1/backups")
    assert admin_backups.status_code == 200
    assert any(item["id"] == row.id and item["status"] == "failed" for item in admin_backups.json()["data"]["items"])
