from __future__ import annotations

import base64
import copy
import json
import logging
import time
from urllib.parse import parse_qsl, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings, reset_settings_cache
from app.models import AuditLog, Membership, Scope, User
from app.services import oidc

ISSUER = "https://idp.example.test"
CLIENT_ID = "fsr-oidc-client"
CLIENT_SECRET = "oidc-client-secret-9f3a7c"
AUTH_ENDPOINT = "https://idp.example.test/oauth2/authorize"
TOKEN_ENDPOINT = "https://idp.example.test/oauth2/token"
JWKS_URI = "https://idp.example.test/oauth2/jwks"
USERINFO_ENDPOINT = "https://idp.example.test/oauth2/userinfo"
DISCOVERY_URL = ISSUER + "/.well-known/openid-configuration"
REDIRECT_URI = "http://testserver/api/v1/auth/oidc/callback"
ACCESS_TOKEN_SENTINEL = "ACCESS-TOKEN-SENTINEL-do-not-leak"
AUTH_CODE = "authorization-code-sentinel"

BASE_ENV = {
    "FSR_OIDC_ENABLED": "1",
    "FSR_OIDC_ISSUER": ISSUER,
    "FSR_OIDC_CLIENT_ID": CLIENT_ID,
    "FSR_OIDC_CLIENT_SECRET": CLIENT_SECRET,
    "FSR_OIDC_REDIRECT_URI": REDIRECT_URI,
    "FSR_OIDC_AUTHORIZATION_ENDPOINT": AUTH_ENDPOINT,
    "FSR_OIDC_TOKEN_ENDPOINT": TOKEN_ENDPOINT,
    "FSR_OIDC_JWKS_URI": JWKS_URI,
    "FSR_OIDC_USERINFO_ENDPOINT": "",
    "FSR_OIDC_SCOPES": "openid profile email",
    "FSR_OIDC_ALLOWED_DOMAINS": "",
    "FSR_OIDC_AUTO_PROVISION": "1",
    "FSR_OIDC_ADMIN_ROLE": "fsr-admin",
    "FSR_OIDC_REQUIRE_EMAIL_VERIFIED": "1",
    "FSR_OIDC_HTTP_TIMEOUT_SECONDS": "2.0",
    "FSR_SECRET_KEY": "test-oidc-state-signing-key",
    "FSR_AUTH_LOCAL_ENABLED": "1",
}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64uint(value: int) -> str:
    return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def _rsa_jwk(key: rsa.RSAPrivateKey, kid: str = "rsa-test") -> dict:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64uint(numbers.n),
        "e": _b64uint(numbers.e),
    }


def _ec_jwk(key: ec.EllipticCurvePrivateKey, kid: str = "ec-test") -> dict:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "EC",
        "kid": kid,
        "use": "sig",
        "alg": "ES256",
        "crv": "P-256",
        "x": _b64url(numbers.x.to_bytes(32, "big")),
        "y": _b64url(numbers.y.to_bytes(32, "big")),
    }


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def other_rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def ec_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(autouse=True)
def clear_oidc_caches():
    oidc.clear_caches()
    yield
    oidc.clear_caches()


@pytest.fixture()
def client(backend):
    test_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    yield test_client
    test_client.close()


def _env_value(value) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if value is None:
        return ""
    return str(value)


def configure(monkeypatch, **overrides) -> None:
    env = dict(BASE_ENV)
    for key, value in overrides.items():
        env["FSR_" + key.upper()] = _env_value(value)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    reset_settings_cache()


class FakeIdP:
    def __init__(
        self,
        *,
        key,
        alg: str,
        kid: str,
        jwk: dict,
        issuer: str = ISSUER,
        authorization_endpoint: str = AUTH_ENDPOINT,
        token_endpoint: str = TOKEN_ENDPOINT,
        jwks_uri: str = JWKS_URI,
        discovery_issuer: str = ISSUER,
        auth_methods=None,
        discovery_override=None,
    ) -> None:
        self.key = key
        self.alg = alg
        self.kid = kid
        self.jwk = jwk
        self.issuer = issuer
        self.authorization_endpoint = authorization_endpoint
        self.token_endpoint = token_endpoint
        self.jwks_uri = jwks_uri
        self.discovery_issuer = discovery_issuer
        self.auth_methods = list(auth_methods or ["client_secret_basic", "client_secret_post"])
        self.extra_keys = []
        self.discovery_override = discovery_override
        self.discovery_error = None
        self.jwks_override = None
        self.token_error = None
        self.token_response_override = None
        self.id_token_factory = None
        self.last_id_token = None
        self.get_calls = []
        self.post_calls = []
        self.discovery_fetches = 0
        self.jwks_fetches = 0

    @property
    def jwks(self) -> dict:
        if self.jwks_override is not None:
            return self.jwks_override
        return {"keys": [self.jwk, *self.extra_keys]}

    def discovery_document(self) -> dict:
        if self.discovery_override is not None:
            return self.discovery_override
        return {
            "issuer": self.discovery_issuer,
            "authorization_endpoint": self.authorization_endpoint,
            "token_endpoint": self.token_endpoint,
            "jwks_uri": self.jwks_uri,
            "userinfo_endpoint": USERINFO_ENDPOINT,
            "token_endpoint_auth_methods_supported": list(self.auth_methods),
        }

    def default_claims(self, nonce_value: str, **overrides) -> dict:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": "sub-default",
            "aud": CLIENT_ID,
            "exp": now + 300,
            "iat": now,
            "nonce": nonce_value,
            "email": "default@example.test",
            "email_verified": True,
            "name": "Default User",
        }
        claims.update(overrides)
        return {key: value for key, value in claims.items() if value is not None}

    def make_id_token(
        self,
        claims: dict,
        *,
        key=None,
        alg: str = None,
        kid: str = None,
        headers: dict = None,
    ) -> str:
        header = {"kid": self.kid if kid is None else kid}
        if headers:
            header.update(headers)
        return jwt.encode(
            claims,
            self.key if key is None else key,
            algorithm=alg or self.alg,
            headers=header,
        )


@pytest.fixture()
def idp(monkeypatch, rsa_key):
    def _build(*, key=None, alg: str = "RS256", kid: str = "rsa-test", jwk=None, **kwargs) -> FakeIdP:
        use_key = key or rsa_key
        if jwk is None:
            jwk = _rsa_jwk(use_key, kid=kid) if alg == "RS256" else _ec_jwk(use_key, kid=kid)
        fake = FakeIdP(key=use_key, alg=alg, kid=kid, jwk=jwk, **kwargs)

        def fake_get(url, *, purpose="DISCOVERY"):
            fake.get_calls.append((purpose, url))
            if purpose == "DISCOVERY":
                if url != DISCOVERY_URL:
                    raise AssertionError(f"unexpected discovery url {url}")
                fake.discovery_fetches += 1
                if fake.discovery_error is not None:
                    raise fake.discovery_error
                return copy.deepcopy(fake.discovery_document())
            if purpose == "JWKS":
                if url != fake.jwks_uri:
                    raise AssertionError(f"unexpected jwks url {url}")
                fake.jwks_fetches += 1
                return copy.deepcopy(fake.jwks)
            raise AssertionError(f"unexpected purpose {purpose}")

        def fake_post(url, data, headers=None):
            fake.post_calls.append((url, dict(data), dict(headers or {})))
            if fake.token_error is not None:
                raise fake.token_error
            if fake.token_response_override is not None:
                return copy.deepcopy(fake.token_response_override)
            if fake.id_token_factory is None:
                raise AssertionError("token endpoint called without a configured token")
            token = fake.id_token_factory(dict(data))
            fake.last_id_token = token
            return {
                "id_token": token,
                "access_token": ACCESS_TOKEN_SENTINEL,
                "token_type": "Bearer",
                "expires_in": 300,
            }

        monkeypatch.setattr(oidc, "_http_get_json", fake_get)
        monkeypatch.setattr(oidc, "_http_post_form", fake_post)
        return fake

    return _build


def begin_login(client, params=None):
    response = client.get("/api/v1/auth/oidc/start", params=params or {})
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    query = dict(parse_qsl(urlsplit(location).query, keep_blank_values=True))
    set_cookie_headers = response.headers.get_list("set-cookie")
    cookie_header = "\n".join(set_cookie_headers)
    return response, location, query, cookie_header


def prepare_token_login(client, fake: FakeIdP, overrides=None, params=None, **sign_kwargs):
    start_response, location, query, cookie_header = begin_login(client, params)
    claims = fake.default_claims(query["nonce"], **(overrides or {}))
    token = fake.make_id_token(claims, **sign_kwargs)
    fake.id_token_factory = lambda data: token
    return start_response, location, query, cookie_header, claims, token


def callback(client, query, code=AUTH_CODE, state=None, extra=None):
    params = {"code": code, "state": query["state"] if state is None else state}
    if extra:
        params.update(extra)
    return client.get("/api/v1/auth/oidc/callback", params=params)


def _merged_set_cookies(response) -> str:
    return "\n".join(response.headers.get_list("set-cookie"))


def assert_failed_redirect(response, client, session=None, reason: str = None):
    assert response.status_code == 302, response.text
    assert response.headers["location"] == "/login?error=oidc_failed"
    assert "fsr_session=" not in _merged_set_cookies(response)
    assert client.cookies.get("fsr_session") is None
    assert client.cookies.get("fsr_oidc_state") is None
    if session is not None and reason is not None:
        session.expire_all()
        rows = session.scalars(
            select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.result == "failed")
        ).all()
        oidc_reasons = [
            row.diff.get("reason")
            for row in rows
            if isinstance(row.diff, dict) and row.diff.get("provider") == "oidc"
        ]
        assert reason in oidc_reasons, oidc_reasons


def user_count(session, email: str = None) -> int:
    session.expire_all()
    statement = select(func.count()).select_from(User)
    if email is not None:
        statement = statement.where(User.email == email)
    return int(session.scalar(statement) or 0)


def test_providers_configuration_and_local_login_toggle(client, monkeypatch):
    # Disabled by default in the backend fixture: legacy boolean plus structured summary.
    response = client.get("/api/v1/auth/providers")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["local"] is True
    assert data["oidc"] is False
    assert data["oidcProvider"] == {
        "enabled": False,
        "loginUrl": "/api/v1/auth/oidc/start",
        "startUrl": "/api/v1/auth/oidc/start",
    }
    oidc_provider = [item for item in data["providers"] if item["id"] == "oidc"][0]
    assert oidc_provider["enabled"] is False
    assert oidc_provider["status"] == "not_configured"
    assert oidc_provider["loginUrl"] == "/api/v1/auth/oidc/start"

    disabled_start = client.get("/api/v1/auth/oidc/start")
    assert disabled_start.status_code == 503
    assert disabled_start.json()["error"]["code"] == "OIDC_DISABLED"
    disabled_callback = client.get("/api/v1/auth/oidc/callback")
    assert disabled_callback.status_code == 503
    assert disabled_callback.json()["error"]["code"] == "OIDC_DISABLED"

    # Enabled but incomplete configuration: still unavailable, never a 500.
    configure(monkeypatch, oidc_issuer="", oidc_client_id="")
    response = client.get("/api/v1/auth/providers")
    data = response.json()["data"]
    assert data["oidc"] is False
    assert data["oidcProvider"]["enabled"] is False
    partial_start = client.get("/api/v1/auth/oidc/start")
    assert partial_start.status_code == 503
    assert partial_start.json()["error"]["code"] == "OIDC_NOT_CONFIGURED"
    partial_callback = client.get("/api/v1/auth/oidc/callback")
    assert partial_callback.status_code == 503
    assert partial_callback.json()["error"]["code"] == "OIDC_NOT_CONFIGURED"

    configure(monkeypatch, oidc_issuer=ISSUER, oidc_client_id="", auth_local_enabled="0")
    response = client.get("/api/v1/auth/providers")
    data = response.json()["data"]
    assert data["local"] is False
    assert data["oidc"] is False
    assert next(item for item in data["providers"] if item["id"] == "local")["enabled"] is False
    local_login = client.post("/api/v1/auth/login", json={"email": "analyst@frontier.local", "password": "demo1234!"})
    assert local_login.status_code == 403
    assert local_login.json()["error"]["code"] == "LOCAL_LOGIN_DISABLED"

    configure(monkeypatch, auth_local_enabled="0")
    response = client.get("/api/v1/auth/providers")
    data = response.json()["data"]
    assert data["local"] is False
    assert data["oidc"] is True
    assert data["oidcProvider"] == {
        "enabled": True,
        "loginUrl": "/api/v1/auth/oidc/start",
        "startUrl": "/api/v1/auth/oidc/start",
    }
    oidc_provider = [item for item in data["providers"] if item["id"] == "oidc"][0]
    assert oidc_provider["enabled"] is True
    assert oidc_provider["status"] == "configured"
    assert oidc_provider["loginUrl"] == "/api/v1/auth/oidc/start"
    assert data["oidcMessage"] is None


def test_start_builds_authorize_url_pkce_state_and_httponly_cookie(client, idp, monkeypatch):
    configure(monkeypatch)
    fake = idp()
    response, location, query, cookie_header = begin_login(
        client, {"return_to": "/admin/review?tab=pending", "next": "/ignored"}
    )
    parsed = urlsplit(location)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == AUTH_ENDPOINT
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT_URI
    assert query["scope"] == "openid profile email"
    assert query["code_challenge_method"] == "S256"
    assert query["state"] and query["nonce"] and query["code_challenge"]
    assert "next" not in query
    assert CLIENT_SECRET not in location
    assert CLIENT_SECRET not in response.text

    lowered_cookie = cookie_header.lower()
    assert "fsr_oidc_state=" in cookie_header
    assert "httponly" in lowered_cookie
    assert "samesite=lax" in lowered_cookie
    assert "path=/" in lowered_cookie
    assert "max-age=600" in lowered_cookie
    state_cookie = client.cookies.get("fsr_oidc_state")
    assert state_cookie and state_cookie != query["state"]

    settings = get_settings()
    state = oidc.validate_state(state_cookie, query["state"], settings)
    assert state["state"] == query["state"]
    assert state["nonce"] == query["nonce"]
    assert state["redirect_uri"] == REDIRECT_URI
    assert state["return_to"] == "/admin/review?tab=pending"
    assert oidc.pkce_challenge(state["code_verifier"]) == query["code_challenge"]
    assert state["code_verifier"] not in location
    assert 43 <= len(state["code_verifier"]) <= 128

    # Unsafe or login-loop return_to values are dropped rather than stored.
    for unsafe in (
        "https://evil.example/phish",
        "//evil.example/phish",
        "/\\evil.example/phish",
        "/login?next=/admin",
        "/%5cevil.example",
    ):
        _, _, unsafe_query, _ = begin_login(client, {"return_to": unsafe})
        unsafe_state = oidc.validate_state(client.cookies.get("fsr_oidc_state"), unsafe_query["state"], settings)
        assert unsafe_state["return_to"] is None
    assert fake.post_calls == []
    assert fake.get_calls == []


def test_callback_provisions_admin_and_reuses_session_cookie_security(
    client, idp, monkeypatch, session, caplog
):
    configure(monkeypatch)
    fake = idp()
    caplog.set_level(logging.DEBUG)
    _, _, query, _, claims, id_token = prepare_token_login(
        client,
        fake,
        overrides={
            "sub": "sub-admin-1",
            "email": "Admin.OIDC@Example.Test",
            "name": "OIDC 管理员",
            "roles": ["viewer", "fsr-admin"],
        },
    )
    response = callback(client, query)
    assert response.status_code == 302, response.text
    assert response.headers["location"] == "/"
    set_cookies = _merged_set_cookies(response)
    assert "fsr_session=" in set_cookies
    session_line = [line for line in response.headers.get_list("set-cookie") if line.startswith("fsr_session=")][0].lower()
    assert "httponly" in session_line
    assert "samesite=lax" in session_line
    assert "path=/" in session_line
    assert "fsr_csrf=" in set_cookies
    assert "fsr_oidc_state=" in set_cookies
    assert client.cookies.get("fsr_session") is not None
    assert client.cookies.get("fsr_csrf") is not None
    assert client.cookies.get("fsr_oidc_state") is None

    # Token request uses authorization_code + PKCE verifier and client_secret_basic.
    assert len(fake.post_calls) == 1
    token_url, form, headers = fake.post_calls[0]
    assert token_url == TOKEN_ENDPOINT
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == AUTH_CODE
    assert form["redirect_uri"] == REDIRECT_URI
    assert form["client_id"] == CLIENT_ID
    assert oidc.pkce_challenge(form["code_verifier"]) == query["code_challenge"]
    assert "client_secret" not in form
    assert headers["Authorization"].startswith("Basic ")
    decoded_basic = base64.b64decode(headers["Authorization"].split(" ", 1)[1]).decode("utf-8")
    assert decoded_basic == f"{CLIENT_ID}:{CLIENT_SECRET}"

    me = client.get("/api/v1/me")
    assert me.status_code == 200
    me_user = me.json()["data"]["user"]
    assert me_user["email"] == "admin.oidc@example.test"
    assert "admin" in me_user["roles"]
    assert me_user["id"] == session.scalar(select(User.id).where(User.email == "admin.oidc@example.test"))

    # The OIDC-issued session still enforces CSRF on writes.
    no_csrf = client.post("/api/v1/search", json={"q": "云舟"})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_FAILED"
    with_csrf = client.post(
        "/api/v1/search", json={"q": "云舟"}, headers={"X-CSRF-Token": client.cookies.get("fsr_csrf")}
    )
    assert with_csrf.status_code == 200

    session.expire_all()
    user = session.scalar(select(User).where(User.email == "admin.oidc@example.test"))
    assert user is not None
    assert user.password_hash is None
    assert user.issuer == ISSUER and user.subject == "sub-admin-1"
    assert user.status == "active"
    assert user.roles == ["admin"]
    assert user.display_name == "OIDC 管理员"
    membership = session.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.scope_id == "company")
    )
    assert membership is not None and membership.role == "employee"
    assert session.get(Scope, "company") is not None

    audit_rows = session.scalars(select(AuditLog)).all()
    audit_text = json.dumps([row.diff for row in audit_rows], default=str, ensure_ascii=False)
    assert any(row.action == "auth.login" and row.result == "ok" and row.diff.get("provider") == "oidc" for row in audit_rows)
    assert any(row.action == "auth.oidc.created" and row.result == "ok" for row in audit_rows)
    assert "auth.login" in [row.action for row in audit_rows]

    # Never leak credentials or tokens into responses, logs or audit.
    response_text_and_headers = response.text + "\n" + "\n".join(f"{k}: {v}" for k, v in response.headers.items())
    for leaked in (CLIENT_SECRET, ACCESS_TOKEN_SENTINEL, id_token, form["code_verifier"], AUTH_CODE):
        assert leaked not in response_text_and_headers
        assert leaked not in audit_text
    for leaked in (CLIENT_SECRET, ACCESS_TOKEN_SENTINEL, id_token, form["code_verifier"]):
        assert leaked not in caplog.text


def test_regular_user_gets_company_membership_and_user_landing(client, idp, monkeypatch, session):
    configure(monkeypatch)
    fake = idp()
    _, _, query, _, claims, _ = prepare_token_login(
        client,
        fake,
        overrides={
            "sub": "sub-regular-1",
            "email": "regular.oidc@example.test",
            "name": None,
            "preferred_username": None,
        },
    )
    response = callback(client, query)
    assert response.status_code == 302
    assert response.headers["location"] == "/portal"
    me = client.get("/api/v1/me")
    assert me.status_code == 200
    me_user = me.json()["data"]["user"]
    assert me_user["globalRoles"] == []
    assert "admin" not in me_user["roles"]
    assert me_user["email"] == "regular.oidc@example.test"
    assert me_user["displayName"].startswith("regular.oidc-")

    session.expire_all()
    user = session.scalar(select(User).where(User.email == "regular.oidc@example.test"))
    assert user.password_hash is None
    assert user.issuer == ISSUER and user.subject == "sub-regular-1"
    membership = session.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.scope_id == "company")
    )
    assert membership is not None and membership.role == "employee"
    assert membership.is_responsible is False
    # Company internal content is readable via the default company membership.
    events = client.get("/api/v1/events")
    assert events.status_code == 200
    assert events.json()["data"]["total"] >= 1


def test_existing_issuer_subject_is_reused_even_if_email_changes(backend, client, idp, monkeypatch, session):
    configure(monkeypatch)
    fake = idp()
    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={"sub": "sub-stable", "email": "first@example.test", "name": "Stable User"},
    )
    first = callback(client, query)
    assert first.status_code == 302
    first_user_id = client.get("/api/v1/me").json()["data"]["user"]["id"]

    second_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query2, _, _, _ = prepare_token_login(
            second_client,
            fake,
            overrides={"sub": "sub-stable", "email": "second@example.test", "name": "Renamed"},
        )
        second = callback(second_client, query2)
        assert second.status_code == 302
        assert second_client.get("/api/v1/me").json()["data"]["user"]["id"] == first_user_id
    finally:
        second_client.close()

    session.expire_all()
    users = session.scalars(select(User).where(User.issuer == ISSUER, User.subject == "sub-stable")).all()
    assert len(users) == 1
    assert users[0].id == first_user_id
    assert users[0].email == "first@example.test"
    assert user_count(session, "second@example.test") == 0
    assert len(session.scalars(select(Membership).where(Membership.user_id == first_user_id)).all()) == 1


def test_verified_email_binds_existing_local_account_without_takeover(client, idp, monkeypatch, session):
    configure(monkeypatch)
    fake = idp()
    session.expire_all()
    before = session.get(User, "usr_analyst")
    before_hash = before.password_hash
    before_policy = before.policy_version
    before_roles = list(before.roles or [])
    before_count = user_count(session)

    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={
            "sub": "sub-analyst",
            "email": "analyst@frontier.local",
            "email_verified": True,
            "name": "Local Analyst",
        },
    )
    response = callback(client, query)
    assert response.status_code == 302
    assert response.headers["location"] == "/portal"
    assert client.get("/api/v1/me").json()["data"]["user"]["id"] == "usr_analyst"

    session.expire_all()
    bound = session.get(User, "usr_analyst")
    assert bound.issuer == ISSUER and bound.subject == "sub-analyst"
    assert bound.password_hash == before_hash
    assert bound.policy_version == before_policy + 1
    assert bound.roles == before_roles
    assert user_count(session) == before_count
    actions = [row.action for row in session.scalars(select(AuditLog)).all()]
    assert "auth.oidc.bound" in actions

    # Local password login keeps working after binding.
    local_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        local_login = local_client.post(
            "/api/v1/auth/login", json={"email": "analyst@frontier.local", "password": "demo1234!"}
        )
        assert local_login.status_code == 200
    finally:
        local_client.close()


@pytest.mark.parametrize(
    "existing_issuer,existing_subject",
    [
        (ISSUER, "another-subject"),
        ("https://other-idp.example.test", "another-subject"),
    ],
)
def test_refuses_to_bind_account_owned_by_another_identity(
    client, idp, monkeypatch, session, existing_issuer, existing_subject
):
    configure(monkeypatch)
    fake = idp()
    session.expire_all()
    target = session.get(User, "usr_analyst")
    target.issuer = existing_issuer
    target.subject = existing_subject
    session.commit()
    before_count = user_count(session)

    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={
            "sub": "sub-new-claim",
            "email": "analyst@frontier.local",
            "email_verified": True,
        },
    )
    response = callback(client, query)
    assert_failed_redirect(response, client, session, "OIDC_ACCOUNT_CONFLICT")
    session.expire_all()
    unchanged = session.get(User, "usr_analyst")
    assert unchanged.issuer == existing_issuer
    assert unchanged.subject == existing_subject
    assert user_count(session) == before_count
    failed = session.scalars(
        select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.result == "failed")
    ).all()
    assert any(row.diff.get("reason") == "OIDC_ACCOUNT_CONFLICT" for row in failed)


def test_auto_provision_disabled_is_generic_and_creates_nothing(client, idp, monkeypatch, session):
    configure(monkeypatch, oidc_auto_provision="0")
    fake = idp()
    before_count = user_count(session)
    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={"sub": "sub-unprovisioned", "email": "unprovisioned@example.test"},
    )
    response = callback(client, query)
    assert_failed_redirect(response, client, session, "OIDC_PROVISIONING_DISABLED")
    assert "unprovisioned@example.test" not in response.text
    assert user_count(session) == before_count
    assert user_count(session, "unprovisioned@example.test") == 0


def test_disabled_users_are_rejected_without_reactivation(client, idp, monkeypatch, session):
    configure(monkeypatch)
    fake = idp()
    session.expire_all()
    local = session.get(User, "usr_analyst")
    local.status = "disabled"
    session.commit()

    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={"sub": "sub-disabled-local", "email": "analyst@frontier.local", "email_verified": True},
    )
    assert_failed_redirect(callback(client, query), client, session, "OIDC_USER_DISABLED")
    session.expire_all()
    still_local = session.get(User, "usr_analyst")
    assert still_local.status == "disabled"
    assert still_local.issuer is None and still_local.subject is None

    # A previously linked but disabled account also cannot log in or be auto-reactivated.
    session.add(
        User(
            id="usr_oidc_disabled",
            email="disabled.oidc@example.test",
            display_name="Disabled OIDC",
            password_hash=None,
            status="disabled",
            roles=[],
            issuer=ISSUER,
            subject="sub-disabled-existing",
        )
    )
    session.commit()
    second_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query2, _, _, _ = prepare_token_login(
            second_client,
            fake,
            overrides={"sub": "sub-disabled-existing", "email": "disabled.oidc@example.test"},
        )
        assert_failed_redirect(callback(second_client, query2), second_client, session, "OIDC_USER_DISABLED")
    finally:
        second_client.close()
    session.expire_all()
    assert session.get(User, "usr_oidc_disabled").status == "disabled"


def test_allowed_email_domains_are_enforced_case_insensitively(backend, client, idp, monkeypatch, session):
    configure(monkeypatch, oidc_allowed_domains="Example.Test, partner.test")
    fake = idp()
    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={"sub": "sub-allowed", "email": "User@EXAMPLE.TEST"},
    )
    allowed = callback(client, query)
    assert allowed.status_code == 302
    assert allowed.headers["location"] == "/portal"
    assert user_count(session, "user@example.test") == 1

    other = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query2, _, _, _ = prepare_token_login(
            other,
            fake,
            overrides={"sub": "sub-denied-domain", "email": "user@evil.test"},
        )
        assert_failed_redirect(callback(other, query2), other, session, "OIDC_DOMAIN_NOT_ALLOWED")
    finally:
        other.close()
    assert user_count(session, "user@evil.test") == 0


def test_email_verified_option_controls_provisioning(backend, client, idp, monkeypatch, session):
    configure(monkeypatch)
    fake = idp()
    _, _, query, _, _, _ = prepare_token_login(
        client,
        fake,
        overrides={"sub": "sub-unverified", "email": "unverified@example.test", "email_verified": False},
    )
    assert_failed_redirect(callback(client, query), client, session, "OIDC_EMAIL_NOT_VERIFIED")
    assert user_count(session, "unverified@example.test") == 0

    configure(monkeypatch, oidc_require_email_verified="0")
    second_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query2, _, _, _ = prepare_token_login(
            second_client,
            fake,
            overrides={"sub": "sub-unverified-2", "email": "unverified2@example.test", "email_verified": False},
        )
        response = callback(second_client, query2)
        assert response.status_code == 302
        assert response.headers["location"] == "/portal"
        assert user_count(session, "unverified2@example.test") == 1
    finally:
        second_client.close()


@pytest.mark.parametrize(
    "case,expected_reason",
    [
        ("wrong_issuer", "OIDC_ID_TOKEN_ISSUER_MISMATCH"),
        ("wrong_audience", "OIDC_ID_TOKEN_AUDIENCE_MISMATCH"),
        ("wrong_azp", "OIDC_ID_TOKEN_AZP_MISMATCH"),
        ("multiple_audience_without_azp", "OIDC_ID_TOKEN_AZP_REQUIRED"),
        ("wrong_nonce", "OIDC_ID_TOKEN_NONCE_MISMATCH"),
        ("missing_nonce", "OIDC_ID_TOKEN_NONCE_MISMATCH"),
        ("expired", "OIDC_ID_TOKEN_EXPIRED"),
        ("not_yet_valid", "OIDC_ID_TOKEN_NOT_YET_VALID"),
        ("future_iat", "OIDC_ID_TOKEN_IAT_INVALID"),
        ("wrong_signature", "OIDC_ID_TOKEN_SIGNATURE_INVALID"),
        ("alg_none", "OIDC_ID_TOKEN_ALG_UNSUPPORTED"),
        ("alg_hs256", "OIDC_ID_TOKEN_ALG_UNSUPPORTED"),
        ("missing_sub", "OIDC_ID_TOKEN_INVALID"),
        ("missing_exp", "OIDC_ID_TOKEN_INVALID"),
        ("missing_email", "OIDC_EMAIL_REQUIRED"),
        ("invalid_email", "OIDC_EMAIL_INVALID"),
        ("email_verified_false", "OIDC_EMAIL_NOT_VERIFIED"),
        ("email_verified_string", "OIDC_EMAIL_NOT_VERIFIED"),
    ],
)
def test_id_token_validation_rejects_bad_tokens(
    client, idp, monkeypatch, session, other_rsa_key, case, expected_reason
):
    configure(monkeypatch)
    fake = idp()
    _, _, query, _, _, _ = prepare_token_login(client, fake)
    now = int(time.time())
    overrides = {
        "sub": f"sub-{case.replace('_', '-')}",
        "email": f"user-{case.replace('_', '-')}@example.test",
    }
    sign_kwargs = {}
    if case == "wrong_issuer":
        overrides["iss"] = "https://other-idp.example.test"
    elif case == "wrong_audience":
        overrides["aud"] = "another-client"
    elif case == "wrong_azp":
        overrides["azp"] = "another-client"
    elif case == "multiple_audience_without_azp":
        overrides["aud"] = [CLIENT_ID, "another-client"]
    elif case == "wrong_nonce":
        overrides["nonce"] = "wrong-nonce"
    elif case == "missing_nonce":
        overrides["nonce"] = None
    elif case == "expired":
        overrides["exp"] = now - 120
    elif case == "not_yet_valid":
        overrides["nbf"] = now + 120
    elif case == "future_iat":
        overrides["iat"] = now + 120
    elif case == "wrong_signature":
        sign_kwargs["key"] = other_rsa_key
        sign_kwargs["kid"] = "rsa-test"
    elif case == "missing_sub":
        overrides["sub"] = None
    elif case == "missing_exp":
        overrides["exp"] = None
    elif case == "missing_email":
        overrides["email"] = None
    elif case == "invalid_email":
        overrides["email"] = "not-an-email"
    elif case == "email_verified_false":
        overrides["email_verified"] = False
    elif case == "email_verified_string":
        overrides["email_verified"] = "true"

    claims = fake.default_claims(query["nonce"], **overrides)
    if case == "alg_none":
        header = _b64url(json.dumps({"alg": "none", "kid": fake.kid}).encode("utf-8"))
        payload = _b64url(json.dumps(claims).encode("utf-8"))
        token = f"{header}.{payload}."
    elif case == "alg_hs256":
        token = jwt.encode(claims, "shared-secret", algorithm="HS256", headers={"kid": fake.kid})
    else:
        token = fake.make_id_token(claims, **sign_kwargs)
    fake.id_token_factory = lambda data: token

    response = callback(client, query)
    assert_failed_redirect(response, client, session, expected_reason)
    assert user_count(session, f"user-{case.replace('_', '-')}@example.test") == 0


def test_state_cookie_tampering_expiry_provider_error_and_replay(
    backend, client, idp, monkeypatch, session
):
    configure(monkeypatch)
    fake = idp()

    # Missing state cookie.
    _, _, query, _ = begin_login(client)
    no_cookie_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        response = callback(no_cookie_client, query)
        assert_failed_redirect(response, no_cookie_client, session, "OIDC_STATE_MISSING")
    finally:
        no_cookie_client.close()
    assert fake.post_calls == []

    # Tampered signed cookie.
    tamper_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, tamper_query, _ = begin_login(tamper_client)
        original = tamper_client.cookies.get("fsr_oidc_state")
        replacement = ("A" if original[-1] != "A" else "B")
        tamper_client.cookies.set(
            "fsr_oidc_state", original[:-1] + replacement, domain="testserver.local", path="/"
        )
        response = callback(tamper_client, tamper_query)
        assert_failed_redirect(response, tamper_client, session, "OIDC_STATE_INVALID")
    finally:
        tamper_client.close()

    # Query state does not match the signed cookie.
    mismatch_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, mismatch_query, _ = begin_login(mismatch_client)
        response = callback(mismatch_client, mismatch_query, state="wrong-state")
        assert_failed_redirect(response, mismatch_client, session, "OIDC_STATE_MISMATCH")
    finally:
        mismatch_client.close()
    assert fake.post_calls == []

    # Expired signed cookie.
    expired_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        expired_payload = {
            "state": "expired-state",
            "nonce": "expired-nonce",
            "code_verifier": "a" * 64,
            "redirect_uri": REDIRECT_URI,
            "issued_at": int(time.time()) - 601,
            "return_to": None,
        }
        expired_client.cookies.set(
            "fsr_oidc_state",
            oidc._encode_state_cookie(expired_payload, get_settings()),
            domain="testserver.local",
            path="/",
        )
        response = expired_client.get(
            "/api/v1/auth/oidc/callback", params={"code": AUTH_CODE, "state": "expired-state"}
        )
        assert_failed_redirect(response, expired_client, session, "OIDC_STATE_EXPIRED")
    finally:
        expired_client.close()
    assert fake.post_calls == []

    # Provider error and missing code after a valid state round-trip.
    for extra, expected_reason in (
        ({"error": "access_denied", "code": None}, "provider_error"),
        ({"code": None}, "missing_code"),
    ):
        error_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
        try:
            _, _, error_query, _ = begin_login(error_client)
            params = {"state": error_query["state"]}
            if extra.get("code"):
                params["code"] = extra["code"]
            if "error" in extra:
                params["error"] = extra["error"]
            response = error_client.get("/api/v1/auth/oidc/callback", params=params)
            assert_failed_redirect(response, error_client, session, expected_reason)
            assert error_client.cookies.get("fsr_oidc_state") is None
        finally:
            error_client.close()
    assert fake.post_calls == []

    # Replay of a consumed state after success is rejected (state cookie cleared).
    replay_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, replay_query, _, _, _ = prepare_token_login(
            replay_client,
            fake,
            overrides={"sub": "sub-replay", "email": "replay@example.test"},
        )
        saved_state_cookie = replay_client.cookies.get("fsr_oidc_state")
        first = callback(replay_client, replay_query)
        assert first.status_code == 302 and first.headers["location"] == "/portal"
        assert replay_client.cookies.get("fsr_oidc_state") is None
        # A copied pre-callback state cookie replayed with the same code is rejected server-side.
        replay_copy = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
        try:
            replay_copy.cookies.set(
                "fsr_oidc_state", saved_state_cookie, domain="testserver.local", path="/"
            )
            replayed = callback(replay_copy, replay_query)
            assert_failed_redirect(replayed, replay_copy, session, "OIDC_STATE_REPLAYED")
        finally:
            replay_copy.close()
    finally:
        replay_client.close()
    assert user_count(session, "replay@example.test") == 1


def test_token_errors_timeouts_and_upstream_failures_do_not_leak(
    client, idp, monkeypatch, session, caplog
):
    configure(monkeypatch)
    fake = idp()
    caplog.set_level(logging.DEBUG)
    _, _, query, _, _, id_token = prepare_token_login(
        client, fake, overrides={"sub": "sub-token-error", "email": "token.error@example.test"}
    )
    fake.token_error = oidc.OIDCError("OIDC_TOKEN_EXCHANGE_FAILED", "登录凭证交换失败。", 503)
    response = callback(client, query)
    assert_failed_redirect(response, client, session, "OIDC_TOKEN_EXCHANGE_FAILED")
    assert user_count(session, "token.error@example.test") == 0

    timeout_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, timeout_query, _, _, _ = prepare_token_login(
            timeout_client, fake, overrides={"sub": "sub-token-timeout", "email": "timeout@example.test"}
        )
        fake.token_error = oidc.OIDCError("OIDC_UPSTREAM_TIMEOUT", "身份提供方响应超时。", 503, True)
        timeout_response = callback(timeout_client, timeout_query)
        assert_failed_redirect(timeout_response, timeout_client, session, "OIDC_UPSTREAM_TIMEOUT")
    finally:
        timeout_client.close()

    missing_token_client = TestClient(client.app, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, missing_query, _, _, _ = prepare_token_login(
            missing_token_client, fake, overrides={"sub": "sub-no-id-token", "email": "no.id@example.test"}
        )
        fake.token_error = None
        fake.id_token_factory = lambda data: None
        missing_response = callback(missing_token_client, missing_query)
        assert_failed_redirect(missing_response, missing_token_client, session, "OIDC_ID_TOKEN_MISSING")
    finally:
        missing_token_client.close()


def test_http_wrapper_timeout_and_error_do_not_leak(monkeypatch, caplog):
    configure(monkeypatch)
    caplog.set_level(logging.DEBUG)

    # Real HTTP wrapper maps timeout and non-200 responses to safe 503 errors.
    def raise_timeout(request):
        raise httpx.ReadTimeout("timed out", request=request)

    monkeypatch.setattr(
        oidc,
        "_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(raise_timeout), timeout=0.5),
    )
    with pytest.raises(oidc.OIDCError) as timeout_exc:
        oidc.exchange_code(AUTH_CODE, "a" * 64, REDIRECT_URI)
    assert timeout_exc.value.status_code == 503
    assert timeout_exc.value.code == "OIDC_UPSTREAM_TIMEOUT"
    assert timeout_exc.value.retryable is True

    def error_response(request):
        return httpx.Response(
            400,
            json={"error": "invalid_grant", "error_description": f"bad request {CLIENT_SECRET}"},
        )

    monkeypatch.setattr(
        oidc,
        "_http_client",
        lambda: httpx.Client(transport=httpx.MockTransport(error_response), timeout=0.5),
    )
    with pytest.raises(oidc.OIDCError) as bad_exc:
        oidc.exchange_code(AUTH_CODE, "a" * 64, REDIRECT_URI)
    assert bad_exc.value.status_code == 503
    assert bad_exc.value.code == "OIDC_TOKEN_EXCHANGE_FAILED"
    assert CLIENT_SECRET not in str(bad_exc.value)
    assert "bad request" not in str(bad_exc.value)
    assert CLIENT_SECRET not in caplog.text
    assert ACCESS_TOKEN_SENTINEL not in caplog.text


def test_discovery_mode_caches_metadata_uses_jwks_and_supports_post_auth(
    backend, client, idp, monkeypatch, session, other_rsa_key
):
    configure(
        monkeypatch,
        oidc_authorization_endpoint="",
        oidc_token_endpoint="",
        oidc_jwks_uri="",
    )
    fake = idp(auth_methods=["client_secret_post"])
    fake.extra_keys = [_rsa_jwk(other_rsa_key, kid="decoy-key")]

    client_one = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, location, query, _, _, _ = prepare_token_login(
            client_one, fake, overrides={"sub": "sub-discovery-1", "email": "discovery1@example.test"}
        )
        assert location.startswith(AUTH_ENDPOINT)
        assert fake.discovery_fetches == 1
        # A second start reuses cached discovery metadata.
        cache_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
        try:
            begin_login(cache_client)
        finally:
            cache_client.close()
        assert fake.discovery_fetches == 1
        response = callback(client_one, query)
        assert response.status_code == 302
        assert response.headers["location"] == "/portal"
        assert client_one.get("/api/v1/me").json()["data"]["user"]["email"] == "discovery1@example.test"
        assert fake.jwks_fetches == 1
        token_url, form, headers = fake.post_calls[-1]
        assert token_url == TOKEN_ENDPOINT
        assert form["client_secret"] == CLIENT_SECRET
        assert "Authorization" not in headers
    finally:
        client_one.close()

    # Key rotation: unknown kid triggers one forced JWKS refresh and succeeds.
    fake.jwks_override = {"keys": [_rsa_jwk(other_rsa_key, kid="rotated-key")]}
    client_two = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query2, _, _, _ = prepare_token_login(
            client_two,
            fake,
            overrides={"sub": "sub-discovery-2", "email": "discovery2@example.test"},
            key=other_rsa_key,
            kid="rotated-key",
        )
        rotated = callback(client_two, query2)
        assert rotated.status_code == 302
        assert rotated.headers["location"] == "/portal"
        assert fake.jwks_fetches == 2
    finally:
        client_two.close()


def test_discovery_validates_issuer_and_blocks_unsafe_endpoints(client, idp, monkeypatch, session):
    configure(
        monkeypatch,
        oidc_authorization_endpoint="",
        oidc_token_endpoint="",
        oidc_jwks_uri="",
    )

    fake = idp(discovery_issuer="https://other-issuer.example.test")
    mismatch = client.get("/api/v1/auth/oidc/start")
    assert mismatch.status_code == 503
    assert mismatch.json()["error"]["code"] == "OIDC_DISCOVERY_ISSUER_MISMATCH"
    assert CLIENT_SECRET not in mismatch.text
    oidc.clear_caches()

    unsafe_documents = [
        {
            "issuer": ISSUER,
            "authorization_endpoint": AUTH_ENDPOINT,
            "token_endpoint": "http://169.254.169.254/latest/meta-data",
            "jwks_uri": JWKS_URI,
        },
        {
            "issuer": ISSUER,
            "authorization_endpoint": AUTH_ENDPOINT,
            "token_endpoint": "http://idp.example.test/oauth2/token",
            "jwks_uri": JWKS_URI,
        },
        {
            "issuer": ISSUER,
            "authorization_endpoint": AUTH_ENDPOINT,
            "token_endpoint": TOKEN_ENDPOINT,
            "jwks_uri": "file:///etc/passwd",
        },
    ]
    for document in unsafe_documents:
        oidc.clear_caches()
        fake = idp(discovery_override=document)
        response = client.get("/api/v1/auth/oidc/start")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "OIDC_DISCOVERY_INVALID"
        assert CLIENT_SECRET not in response.text
        assert all(url == DISCOVERY_URL for _, url in fake.get_calls)

    # Discovery transport failure is explicit 503, not a 500 or leaked detail.
    oidc.clear_caches()
    fake = idp()
    fake.discovery_error = oidc.OIDCError("OIDC_DISCOVERY_FAILED", "身份提供方返回异常。", 503, True)
    failed = client.get("/api/v1/auth/oidc/start")
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "OIDC_DISCOVERY_FAILED"
    assert CLIENT_SECRET not in failed.text


def test_es256_id_token_is_accepted(client, idp, monkeypatch, session, ec_key):
    configure(monkeypatch)
    fake = idp(key=ec_key, alg="ES256", kid="ec-test", jwk=_ec_jwk(ec_key, "ec-test"))
    _, _, query, _, _, token = prepare_token_login(
        client, fake, overrides={"sub": "sub-es256", "email": "es256@example.test"}
    )
    response = callback(client, query)
    assert response.status_code == 302
    assert response.headers["location"] == "/portal"
    assert jwt.get_unverified_header(token)["alg"] == "ES256"
    assert client.get("/api/v1/me").status_code == 200
    assert user_count(session, "es256@example.test") == 1


@pytest.mark.parametrize(
    "return_to,expected_location",
    [
        ("/reports?tab=mine", "/reports?tab=mine"),
        ("/admin/review", "/admin/review"),
        ("https://evil.example/phish", "/"),
        ("//evil.example/phish", "/"),
        ("/\\evil.example/phish", "/"),
        ("/login?next=/admin", "/"),
    ],
)
def test_return_to_only_allows_same_origin_relative_paths(
    backend, idp, monkeypatch, session, return_to, expected_location
):
    configure(monkeypatch)
    fake = idp()
    test_client = TestClient(backend, follow_redirects=False, raise_server_exceptions=False)
    try:
        _, _, query, _, _, _ = prepare_token_login(
            test_client,
            fake,
            overrides={"sub": "sub-return-to", "email": "return.to@example.test", "roles": ["fsr-admin"]},
            params={"return_to": return_to},
        )
        response = callback(test_client, query)
        assert response.status_code == 302
        assert response.headers["location"] == expected_location
        assert "evil.example" not in response.headers["location"]
    finally:
        test_client.close()
