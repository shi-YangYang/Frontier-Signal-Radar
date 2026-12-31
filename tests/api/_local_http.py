"""Loopback-only HTTP test servers for real transport security scenarios.

Everything here binds to 127.0.0.1 on an ephemeral port and speaks real HTTP
over sockets. These helpers deliberately do not patch application HTTP clients,
DNS resolution, or signature verification.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, parse_qsl, unquote_plus, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

OIDC_ACCESS_TOKEN_SENTINEL = "REAL-LOCAL-IDP-ACCESS-TOKEN-SENTINEL-7f4c2a"


@dataclass(frozen=True)
class CapturedRequest:
    method: str
    path: str
    headers: Dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


@dataclass
class HTTPAction:
    status: int = 200
    body: bytes = b""
    headers: Dict[str, str] = field(default_factory=dict)
    delay: float = 0.0
    drop: bool = False


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    owner: Any = None


class _RecordingHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header) if length_header else 0
        except ValueError:
            length = -1
        if length < 0 or length > 10 * 1024 * 1024:
            self.send_error(400, "invalid content length")
            return
        body = self.rfile.read(length) if length else b""
        request = CapturedRequest(
            method=self.command,
            path=self.path,
            headers={key.lower(): value for key, value in self.headers.items()},
            body=body,
        )
        owner = self.server.owner
        with owner._lock:
            owner.requests.append(request)
        action = owner._responder(request)
        if action.drop:
            # The request has been received in full. Close without any HTTP
            # status line/headers/body so the client sees a lost receipt.
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        if action.delay:
            time.sleep(action.delay)
        try:
            self.send_response(action.status)
            has_content_type = any(key.lower() == "content-type" for key in action.headers)
            if action.headers:
                for key, value in action.headers.items():
                    if key.lower() in ("content-length", "connection"):
                        continue
                    self.send_header(key, value)
            if not has_content_type and action.body:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(action.body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if action.body:
                self.wfile.write(action.body)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class LocalHTTPServer:
    """Real loopback HTTP server recording every fully received request."""

    def __init__(self, responder: Callable[[CapturedRequest], HTTPAction]) -> None:
        self._responder = responder
        self._lock = threading.Lock()
        self.requests: List[CapturedRequest] = []
        self._httpd = _ThreadingHTTPServer(("127.0.0.1", 0), _RecordingHandler)
        self._httpd.owner = self
        self._thread: Optional[threading.Thread] = None
        self.port = int(self._httpd.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"

    def start(self) -> "LocalHTTPServer":
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
            name=f"local-http-{self.port}",
        )
        self._thread.start()
        return self

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "LocalHTTPServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64uint(value: int) -> str:
    return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def rsa_public_jwk(key: rsa.RSAPrivateKey, kid: str) -> Dict[str, Any]:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64uint(numbers.n),
        "e": _b64uint(numbers.e),
    }


@dataclass
class _AuthorizationCode:
    code: str
    nonce: str
    code_challenge: str
    redirect_uri: str
    client_id: str
    used: bool = False


class LocalOIDCIdentityProvider:
    """Minimal real HTTP OIDC IdP: discovery, authorize, token and JWKS."""

    def __init__(
        self,
        *,
        private_key: rsa.RSAPrivateKey,
        kid: str = "real-local-rsa-1",
        client_id: str,
        client_secret: str,
        redirect_uri: str,
    ) -> None:
        self.private_key = private_key
        self.kid = kid
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.jwk = rsa_public_jwk(private_key, kid)
        self.jwks_override: Optional[Dict[str, Any]] = None

        self.subject = "sub-real-local-1"
        self.email = "alice@example.test"
        self.email_verified = True
        self.name: Optional[str] = "Alice Local"
        self.roles: Optional[List[str]] = None
        self.claim_overrides: Dict[str, Any] = {}

        self.discovery_status: int = 200
        self.discovery_body: Optional[bytes] = None
        self.discovery_content_type = "application/json"
        self.discovery_metadata_override: Optional[Dict[str, Any]] = None
        self.token_status: Optional[int] = None
        self.token_error_body: Optional[bytes] = None
        self.token_error_content_type = "application/json"
        self.token_delay = 0.0

        self.discovery_fetches = 0
        self.jwks_fetches = 0
        self.authorize_requests = 0
        self.token_requests: List[CapturedRequest] = []
        self.last_token_form: Dict[str, str] = {}
        self.last_token_headers: Dict[str, str] = {}
        self.last_pkce_verified = False
        self.last_id_token: Optional[str] = None
        self._codes: Dict[str, _AuthorizationCode] = {}
        self._lock = threading.Lock()

        self._http = LocalHTTPServer(self._handle).start()
        self.port = self._http.port
        self.issuer = self._http.base_url
        self.authorization_endpoint = f"{self.issuer}/authorize"
        self.token_endpoint = f"{self.issuer}/token"
        self.jwks_uri = f"{self.issuer}/jwks"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LocalOIDCIdentityProvider":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _json(self, status: int, payload: Any) -> HTTPAction:
        return HTTPAction(
            status=status,
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    def discovery_document(self) -> Dict[str, Any]:
        if self.discovery_metadata_override is not None:
            return dict(self.discovery_metadata_override)
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.authorization_endpoint,
            "token_endpoint": self.token_endpoint,
            "jwks_uri": self.jwks_uri,
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }

    def _discovery(self) -> HTTPAction:
        with self._lock:
            self.discovery_fetches += 1
        if self.discovery_body is not None:
            return HTTPAction(
                status=self.discovery_status,
                body=self.discovery_body,
                headers={"Content-Type": self.discovery_content_type},
            )
        if self.discovery_status != 200:
            return HTTPAction(
                status=self.discovery_status,
                body=b'{"error":"temporarily unavailable"}',
                headers={"Content-Type": "application/json"},
            )
        return self._json(200, self.discovery_document())

    def _jwks(self) -> HTTPAction:
        with self._lock:
            self.jwks_fetches += 1
        if self.jwks_override is not None:
            return self._json(200, self.jwks_override)
        return self._json(200, {"keys": [self.jwk]})

    def _authorize(self, path: str) -> HTTPAction:
        query = dict(parse_qsl(urlsplit(path).query, keep_blank_values=True))
        with self._lock:
            self.authorize_requests += 1
        required = ("response_type", "client_id", "redirect_uri", "state", "nonce", "code_challenge")
        if any(not query.get(key) for key in required):
            return self._json(400, {"error": "invalid_request"})
        if query["response_type"] != "code" or query["client_id"] != self.client_id:
            return self._json(400, {"error": "invalid_request"})
        if query["redirect_uri"] != self.redirect_uri:
            return self._json(400, {"error": "invalid_redirect_uri"})
        if query.get("code_challenge_method") != "S256":
            return self._json(400, {"error": "invalid_request"})
        if "openid" not in query.get("scope", "").split():
            return self._json(400, {"error": "invalid_scope"})
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._codes[code] = _AuthorizationCode(
                code=code,
                nonce=query["nonce"],
                code_challenge=query["code_challenge"],
                redirect_uri=query["redirect_uri"],
                client_id=query["client_id"],
            )
        target = query["redirect_uri"] + "?" + urlencode({"code": code, "state": query["state"]})
        return HTTPAction(status=302, headers={"Location": target})

    def _token(self, request: CapturedRequest) -> HTTPAction:
        with self._lock:
            self.token_requests.append(request)
        try:
            form = {
                key: values[0]
                for key, values in parse_qs(
                    request.body.decode("utf-8"), keep_blank_values=True
                ).items()
            }
        except Exception:
            return self._json(400, {"error": "invalid_request"})
        with self._lock:
            self.last_token_form = dict(form)
            self.last_token_headers = dict(request.headers)
        if self.token_delay:
            time.sleep(self.token_delay)
        if self.token_status is not None:
            body = self.token_error_body
            if body is None:
                body = b'{"error":"invalid_grant"}'
            return HTTPAction(
                status=self.token_status,
                body=body,
                headers={"Content-Type": self.token_error_content_type},
            )

        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(authorization.split(" ", 1)[1]).decode("utf-8")
                client_id, _, client_secret = decoded.partition(":")
                client_id = unquote_plus(client_id)
                client_secret = unquote_plus(client_secret)
            except Exception:
                return self._json(401, {"error": "invalid_client"})
        elif "client_secret" in form:
            client_id = form.get("client_id", "")
            client_secret = form.get("client_secret", "")
        else:
            return self._json(401, {"error": "invalid_client"})
        if not (
            hmac.compare_digest(client_id, self.client_id)
            and hmac.compare_digest(client_secret, self.client_secret)
        ):
            return self._json(401, {"error": "invalid_client"})
        if form.get("grant_type") != "authorization_code" or form.get("client_id") != self.client_id:
            return self._json(400, {"error": "invalid_request"})
        code = form.get("code", "")
        verifier = form.get("code_verifier", "")
        with self._lock:
            record = self._codes.get(code)
            if record is None or record.used:
                return self._json(400, {"error": "invalid_grant"})
            if record.client_id != client_id or form.get("redirect_uri") != record.redirect_uri:
                return self._json(400, {"error": "invalid_grant"})
            computed = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
            if not hmac.compare_digest(computed, record.code_challenge):
                return self._json(400, {"error": "invalid_grant"})
            record.used = True
            self.last_pkce_verified = True
            nonce = record.nonce

        now = int(time.time())
        claims: Dict[str, Any] = {
            "iss": self.issuer,
            "sub": self.subject,
            "aud": self.client_id,
            "azp": self.client_id,
            "email": self.email,
            "email_verified": self.email_verified,
            "nonce": nonce,
            "iat": now,
            "exp": now + 300,
        }
        if self.name is not None:
            claims["name"] = self.name
        if self.roles is not None:
            claims["roles"] = list(self.roles)
        claims.update(self.claim_overrides)
        claims = {key: value for key, value in claims.items() if value is not None}
        token = jwt.encode(
            claims,
            self.private_key,
            algorithm="RS256",
            headers={"kid": self.kid},
        )
        with self._lock:
            self.last_id_token = token
        return self._json(
            200,
            {
                "id_token": token,
                "access_token": OIDC_ACCESS_TOKEN_SENTINEL,
                "token_type": "Bearer",
                "expires_in": 300,
            },
        )

    def _handle(self, request: CapturedRequest) -> HTTPAction:
        parts = urlsplit(request.path)
        if parts.path == "/.well-known/openid-configuration" and request.method == "GET":
            return self._discovery()
        if parts.path == "/jwks" and request.method == "GET":
            return self._jwks()
        if parts.path == "/authorize" and request.method == "GET":
            return self._authorize(request.path)
        if parts.path == "/token" and request.method == "POST":
            return self._token(request)
        return self._json(404, {"error": "not_found"})

    def approve(self, authorize_url: str) -> Dict[str, str]:
        """Simulate the user's browser approving the authorization request."""
        parsed = urlsplit(authorize_url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port != self.port:
            raise AssertionError(f"authorize URL is not this loopback IdP: {authorize_url}")
        with httpx.Client(timeout=2.0, follow_redirects=False, trust_env=False) as client:
            response = client.get(authorize_url)
        if response.status_code != 302:
            raise AssertionError(f"authorize endpoint returned {response.status_code}: {response.text}")
        target = urlsplit(response.headers["location"])
        code = dict(parse_qsl(target.query, keep_blank_values=True)).get("code")
        state = dict(parse_qsl(target.query, keep_blank_values=True)).get("state")
        if not code or not state:
            raise AssertionError("authorize redirect is missing code or state")
        return {"code": code, "state": state, "location": response.headers["location"]}
