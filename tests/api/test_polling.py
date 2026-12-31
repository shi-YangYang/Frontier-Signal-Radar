from __future__ import annotations

from app.config import reset_settings_cache
from app.services import collect


def test_polling_overview_and_trigger_permissions(backend, admin, employee, monkeypatch):
    overview = admin.get("/api/v1/polling/overview")
    assert overview.status_code == 200, overview.text
    data = overview.json()["data"]
    assert data["environment"]["name"] == "test"
    assert data["environment"]["label"] == "测试环境"
    assert data["environment"]["isProduction"] is False
    assert data["canRun"] is True
    assert data["summary"]["sourcesTotal"] >= 2
    assert isinstance(data["recentMessages"], list)
    assert isinstance(data["recentPolls"], list)

    employee_overview = employee.get("/api/v1/polling/overview")
    assert employee_overview.status_code == 200
    assert employee_overview.json()["data"]["canRun"] is False

    denied = employee.post("/api/v1/polling/run", json={"limit": 2})
    assert denied.status_code == 403

    import app.routers.polling as polling_router

    captured: dict = {}

    def fake_catalog(db, scope_id=None):
        captured["catalog_scope"] = scope_id
        return {"imported": 135, "skipped": 0}

    def fake_poll(**kwargs):
        captured.update(kwargs)
        return {
            "count": 1,
            "results": [
                {
                    "sourceId": "src-demo",
                    "sourceName": "Demo Source",
                    "status": "succeeded",
                    "fetched": 3,
                    "createdPosts": 2,
                    "rejectedByQuality": 1,
                    "error": None,
                }
            ],
        }

    monkeypatch.setattr(polling_router.source_catalog, "ensure_default_catalog", fake_catalog)
    monkeypatch.setattr(polling_router, "poll_sources_sync", fake_poll)

    run = admin.post("/api/v1/polling/run", json={"limit": 99})
    assert run.status_code == 200, run.text
    payload = run.json()["data"]
    assert payload["catalogImported"] == 135
    assert payload["polled"] == 1
    assert payload["results"][0]["createdPosts"] == 2
    assert captured["catalog_scope"] == "company"
    assert captured["limit"] == 5
    assert captured["force"] is True
    assert captured["respect_interval"] is False


def test_catalog_hosts_remain_blocked_outside_source_fetch(monkeypatch):
    monkeypatch.setenv("FSR_ALLOWED_OUTBOUND_HOSTS", "")
    monkeypatch.setenv("FSR_ALLOW_CATALOG_HOSTS", "1")
    reset_settings_cache()
    collect._catalog_hosts.cache_clear()
    try:
        assert collect._host_allowed("openai.com", allow_catalog=True) is True
        assert collect._host_allowed("openai.com") is False
        assert collect._host_allowed("evil.test", allow_catalog=True) is False
        monkeypatch.setenv("FSR_ALLOW_CATALOG_HOSTS", "0")
        reset_settings_cache()
        assert collect._host_allowed("openai.com", allow_catalog=True) is False
    finally:
        collect._catalog_hosts.cache_clear()
        reset_settings_cache()
