from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

# Safe isolated defaults before importing the app modules.
os.environ["FSR_TESTING"] = "1"
os.environ["FSR_ENV"] = "test"
os.environ["FSR_DATABASE_URL"] = "sqlite:////tmp/fsr_pytest_bootstrap.sqlite3"
os.environ["FSR_DEMO_DATA"] = "0"
os.environ["FSR_AUTO_CREATE"] = "0"
os.environ["FSR_ALLOW_DEFAULT_ADMIN"] = "0"
os.environ["FSR_MODEL_ENABLED"] = "0"
os.environ["FSR_REDIS_URL"] = ""
os.environ["FSR_EXTERNAL_DELIVERY_ENABLED"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import db as db_module  # noqa: E402
from app import security as security_module  # noqa: E402
from app.config import reset_settings_cache  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_demo  # noqa: E402

DEMO_PASSWORD = "demo1234!"


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: API integration tests using isolated SQLite")


@pytest.fixture()
def backend(tmp_path, monkeypatch):
    db_path = tmp_path / "fsr-test.sqlite3"
    monkeypatch.setenv("FSR_DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("FSR_STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("FSR_DEMO_DATA", "0")
    monkeypatch.setenv("FSR_AUTO_CREATE", "0")
    monkeypatch.setenv("FSR_ALLOW_DEFAULT_ADMIN", "0")
    monkeypatch.setenv("FSR_ADMIN_PASSWORD", "")
    monkeypatch.setenv("FSR_MODEL_ENABLED", "0")
    monkeypatch.setenv("FSR_MODEL_PROVIDER", "")
    monkeypatch.setenv("FSR_MODEL_NAME", "offline-rules")
    monkeypatch.setenv("FSR_REDIS_URL", "")
    monkeypatch.setenv("FSR_EXTERNAL_DELIVERY_ENABLED", "0")
    monkeypatch.setenv("FSR_ENV", "test")
    monkeypatch.setenv("FSR_OIDC_ENABLED", "0")
    monkeypatch.setenv("FSR_DIRECTORY_ENABLED", "0")
    reset_settings_cache()
    db_module.reset_engine(f"sqlite:///{db_path}")
    db_module.create_all()
    session = db_module.SessionLocal()
    try:
        seed_demo(session)
    finally:
        session.close()
    security_module._login_attempts.clear()
    yield app
    reset_settings_cache()
    security_module._login_attempts.clear()


@pytest.fixture()
def anon(backend):
    client = TestClient(backend, raise_server_exceptions=False)
    yield client
    client.close()


@pytest.fixture()
def make_client(backend):
    clients = []

    def _make(email: str, password: str = DEMO_PASSWORD) -> TestClient:
        client = TestClient(backend, raise_server_exceptions=False)
        response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        token = response.json()["data"]["csrfToken"]
        client.headers.update({"X-CSRF-Token": token})
        clients.append(client)
        return client

    yield _make
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


@pytest.fixture()
def admin(make_client):
    return make_client("admin@frontier.local")


@pytest.fixture()
def auditor(make_client):
    return make_client("auditor@frontier.local")


@pytest.fixture()
def analyst(make_client):
    return make_client("analyst@frontier.local")


@pytest.fixture()
def employee(make_client):
    return make_client("employee@frontier.local")


@pytest.fixture()
def reviewer(make_client):
    return make_client("reviewer@frontier.local")


@pytest.fixture()
def lead(make_client):
    return make_client("lead@frontier.local")


@pytest.fixture()
def eng(make_client):
    return make_client("eng@frontier.local")


@pytest.fixture()
def session():
    s = db_module.SessionLocal()
    try:
        yield s
    finally:
        s.close()


def create_user_via_api(admin_client, email: str, password: str = "password123!", display_name: str = "测试用户", roles=None, memberships=None):
    response = admin_client.post(
        "/api/v1/users",
        json={
            "email": email,
            "password": password,
            "displayName": display_name,
            "roles": roles or [],
            "memberships": memberships or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]
