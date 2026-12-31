from __future__ import annotations

import json

from app.config import get_settings, reset_settings_cache
from tests.api._local_http import HTTPAction, LocalHTTPServer


def test_local_model_outage_degrades_and_stays_on_local_endpoint(analyst, backend, monkeypatch):
    """A real local OpenAI-compatible endpoint returning 503 must degrade to offline rules.

    The model configuration points only at the loopback server; no external provider is
    contacted and no tool/side effect is triggered by evidence text.
    """
    def responder(request):
        return HTTPAction(status=503, body=json.dumps({"error": "local model unavailable"}).encode())

    with LocalHTTPServer(responder) as server:
        monkeypatch.setenv("FSR_MODEL_ENABLED", "1")
        monkeypatch.setenv("FSR_MODEL_PROVIDER", "openai-compatible")
        monkeypatch.setenv("FSR_MODEL_BASE_URL", f"{server.base_url}/v1")
        monkeypatch.setenv("FSR_MODEL_NAME", "local-test-model")
        monkeypatch.setenv("FSR_MODEL_API_KEY_REF", "env:LOCAL_MODEL_TEST_KEY")
        monkeypatch.setenv("FSR_MODEL_MAX_RETRIES", "0")
        monkeypatch.setenv("FSR_MODEL_TIMEOUT_SECONDS", "2")
        monkeypatch.setenv("LOCAL_MODEL_TEST_KEY", "real-local-model-test-key")
        reset_settings_cache()
        try:
            assert get_settings().model_enabled is True
            response = analyst.post("/api/v1/events/evt-1/analysis", json={"language": "zh-CN"})
            assert response.status_code in (200, 201), response.text
            data = response.json()["data"]
            assert data["degraded"] is True
            assert data["degradedReason"]
            assert data["model"] in ("offline-rules", "local-test-model")
            assert data["facts"], "offline fallback should still produce conservative facts"
            assert data["analysisRunId"]
            assert len(server.requests) >= 1
            assert all(request.method == "POST" for request in server.requests)
            assert all(request.path.startswith("/v1/chat/completions") for request in server.requests)
            body = json.dumps(data, ensure_ascii=False)
            assert "real-local-model-test-key" not in body
            assert "local model unavailable" not in body
        finally:
            reset_settings_cache()
