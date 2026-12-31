from __future__ import annotations

import json

from sqlalchemy import select

from app.config import reset_settings_cache
from app.models import AnalysisRun
from app.services import model_gateway




def _completion(content: str, *, model: str = "test-model", cost: float = 0.0012) -> dict:
    return {
        "status_code": 200,
        "text": json.dumps({
            "id": "chatcmpl-test",
            "model": model,
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160, "cost": cost},
        }, ensure_ascii=False),
    }


def test_credential_references_env_dsh_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FSR_TEST_SECRET", "env-secret-value")
    assert model_gateway.resolve_credential_ref("env:FSR_TEST_SECRET") == "env-secret-value"
    creds = tmp_path / "credentials.yaml"
    creds.write_text("version: 1\nrefs:\n  OPENCODE_GO_API_KEY: dsh-secret-value\n  OTHER: x\n", encoding="utf-8")
    monkeypatch.setenv("FSR_DSH_CREDENTIALS_FILE", str(creds))
    assert model_gateway.resolve_credential_ref("dsh:OPENCODE_GO_API_KEY") == "dsh-secret-value"
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("file-secret-value\n", encoding="utf-8")
    assert model_gateway.resolve_credential_ref(f"file:{secret_file}") == "file-secret-value"
    assert model_gateway.credential_available("env:FSR_DOES_NOT_EXIST") is False


def test_real_gateway_mocked_success_citations_and_cost(backend, analyst, session, monkeypatch):
    monkeypatch.setenv("FSR_MODEL_ENABLED", "1")
    monkeypatch.setenv("FSR_MODEL_PROVIDER", "openai-compatible")
    monkeypatch.setenv("FSR_MODEL_BASE_URL", "http://model-gateway.test/v1")
    monkeypatch.setenv("FSR_MODEL_NAME", "test-model")
    monkeypatch.setenv("FSR_MODEL_API_KEY_REF", "env:FSR_TEST_MODEL_KEY")
    monkeypatch.setenv("FSR_TEST_MODEL_KEY", "test-secret-key")
    reset_settings_cache()
    captured = {}
    content = json.dumps({
        "shortAnswer": "白桦云将云舟推理 API 按量计费单价下调 20%，适用于中国大陆区域。",
        "basis": [{"evidenceId": "evd-1", "statement": "按量计费单价下调 20%，适用于中国大陆区域。"}],
        "citations": [{"evidenceId": "evd-1", "quote": "按量计费单价下调 20%"}],
        "gaps": ["企业合同是否同步调价待核实。"],
        "insufficient": False,
    }, ensure_ascii=False)

    def fake_post(url, headers, payload, timeout):
        captured.update({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        return _completion(content)

    monkeypatch.setattr(model_gateway, "_post_json", fake_post)
    response = analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"})
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["model"] == "test-model"
    assert data["degraded"] is False and data["degradedReason"] is None
    assert data["citations"] and data["citations"][0]["evidenceId"] == "evd-1"
    assert data["basis"] and data["basis"][0]["eventId"] == "evt-1"
    assert captured["url"] == "http://model-gateway.test/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer test-secret-key"
    assert "x-opencode-session" not in captured["headers"]
    assert captured["payload"]["model"] == "test-model"
    assert len(captured["payload"]["messages"]) == 2
    session.expire_all()
    run = session.scalars(select(AnalysisRun).where(AnalysisRun.model == "test-model")).all()[-1]
    assert run.cost_usd == 0.0012
    assert run.validation["externalModelUsed"] is True
    assert run.tokens_in == 120 and run.tokens_out == 40


def test_opencode_go_header_and_single_repair(backend, analyst, session, monkeypatch):
    monkeypatch.setenv("FSR_MODEL_ENABLED", "1")
    monkeypatch.setenv("FSR_MODEL_PROVIDER", "opencode-go")
    monkeypatch.setenv("FSR_MODEL_BASE_URL", "https://opencode.ai/inference/go/openai/v1")
    monkeypatch.setenv("FSR_MODEL_NAME", "deepseek-v4.1-flash")
    monkeypatch.setenv("FSR_MODEL_API_KEY_REF", "env:FSR_TEST_MODEL_KEY")
    monkeypatch.setenv("FSR_TEST_MODEL_KEY", "test-secret-key")
    reset_settings_cache()
    calls = {"count": 0, "headers": []}

    def fake_post(url, headers, payload, timeout):
        calls["count"] += 1
        calls["headers"].append(dict(headers))
        if calls["count"] == 1:
            bad = {"shortAnswer": "不实回答", "basis": [{"evidenceId": "evd-does-not-exist", "statement": "x"}],
                   "citations": [{"evidenceId": "evd-does-not-exist", "quote": "x"}], "gaps": [], "insufficient": False}
            return _completion(json.dumps(bad, ensure_ascii=False))
        good = {
            "shortAnswer": "云舟推理 API 按量计费单价下调 20%，适用于中国大陆区域。",
            "basis": [{"evidenceId": "evd-1", "statement": "按量计费单价下调 20%。"}],
            "citations": [{"evidenceId": "evd-1", "quote": "按量计费单价下调 20%"}],
            "gaps": ["企业合同条款待核实。"],
            "insufficient": False,
        }
        return _completion(json.dumps(good, ensure_ascii=False), model="deepseek-v4.1-flash", cost=0.002)

    monkeypatch.setattr(model_gateway, "_post_json", fake_post)
    response = analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"})
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["model"] == "deepseek-v4.1-flash" and data["degraded"] is False
    assert calls["count"] == 2
    for headers in calls["headers"]:
        assert headers["x-opencode-session"].startswith("fsr-")
        assert headers["Authorization"] == "Bearer test-secret-key"
    assert len([m for m in calls["headers"]]) == 2
    session.expire_all()
    run = session.scalars(select(AnalysisRun).where(AnalysisRun.model == "deepseek-v4.1-flash")).all()[-1]
    assert run.validation["repaired"] is True
    assert abs(run.cost_usd - 0.0032) < 1e-9
    assert run.tokens_in == 240


def test_invalid_model_output_degrades_to_offline(backend, analyst, session, monkeypatch):
    monkeypatch.setenv("FSR_MODEL_ENABLED", "1")
    monkeypatch.setenv("FSR_MODEL_PROVIDER", "openai-compatible")
    monkeypatch.setenv("FSR_MODEL_BASE_URL", "http://model-gateway.test/v1")
    monkeypatch.setenv("FSR_MODEL_NAME", "bad-model")
    monkeypatch.setenv("FSR_MODEL_API_KEY_REF", "env:FSR_TEST_MODEL_KEY")
    monkeypatch.setenv("FSR_TEST_MODEL_KEY", "test-secret-key")
    reset_settings_cache()
    bad = json.dumps({
        "shortAnswer": "完全不存在的证据结论",
        "basis": [{"evidenceId": "evd-unknown", "statement": "x"}],
        "citations": [{"evidenceId": "evd-unknown", "quote": "x"}],
        "gaps": [], "insufficient": False,
    })
    monkeypatch.setattr(model_gateway, "_post_json", lambda *a, **k: _completion(bad))
    response = analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"})
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["model"] == "offline-rules" and data["degraded"] is True
    assert "降级" in data["degradedReason"]
    assert all(c["evidenceId"] != "evd-unknown" for c in data["citations"])
    assert any("模型调用失败" in gap for gap in data["gaps"])
    session.expire_all()
    run = session.scalars(select(AnalysisRun)).all()[-1]
    assert run.status == "degraded" and run.validation.get("fallback") is True
    assert "test-secret-key" not in json.dumps(run.validation, ensure_ascii=False)


def test_numeric_mismatch_is_rejected_before_publishing(backend, analyst, monkeypatch):
    monkeypatch.setenv("FSR_MODEL_ENABLED", "1")
    monkeypatch.setenv("FSR_MODEL_BASE_URL", "http://model-gateway.test/v1")
    monkeypatch.setenv("FSR_MODEL_MODEL", "x") if False else None
    monkeypatch.setenv("FSR_MODEL_NAME", "bad-numbers")
    monkeypatch.setenv("FSR_MODEL_API_KEY_REF", "env:FSR_TEST_MODEL_KEY")
    monkeypatch.setenv("FSR_TEST_MODEL_KEY", "test-secret-key")
    reset_settings_cache()
    bad = json.dumps({
        "shortAnswer": "云舟推理 API 单价从 10 美元降至 8 美元。",
        "basis": [{"evidenceId": "evd-1", "statement": "单价降至 8 美元。"}],
        "citations": [{"evidenceId": "evd-1", "quote": "按量计费单价下调 20%"}],
        "gaps": [], "insufficient": False,
    }, ensure_ascii=False)
    monkeypatch.setattr(model_gateway, "_post_json", lambda *a, **k: _completion(bad))
    response = analyst.post("/api/v1/answers", json={"question": "云舟推理 API 价格有什么变化？"})
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["model"] == "offline-rules" and data["degraded"] is True
    assert "8 美元" not in data["shortAnswer"]

