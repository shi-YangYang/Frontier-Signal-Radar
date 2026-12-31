from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import db as db_module
from .config import get_settings
from .idempotency import (
    POLL_SECONDS,
    WAIT_SECONDS,
    complete_idempotency,
    inspect_idempotency,
    policy_token,
    release_idempotency,
    request_operation,
    reserve_idempotency,
)
from .security import (
    ApiError,
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    error_body,
    hash_body,
    lookup_session,
    verify_csrf,
)

logger = logging.getLogger("fsr.api")
VERSION = "1.0.0"


def _trace_id(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or uuid.uuid4().hex[:16]


def _error_response(status_code: int, code: str, message: str, request: Request, *, retryable: bool = False, field_errors=None, **extra) -> JSONResponse:
    err = ApiError(status_code, code, message, field_errors=field_errors or [], retryable=retryable, **extra)
    return JSONResponse(status_code=status_code, content=error_body(err, _trace_id(request)))


def _request_has_csrf_exemption(request: Request) -> bool:
    path = request.url.path.rstrip("/")
    return path.endswith("/auth/login")


_IDEMPOTENT_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_IDEMPOTENCY_MAX_RESPONSE_BYTES = 1_000_000


def _request_body_hash(raw: bytes) -> str:
    if not raw:
        return hash_body({})
    try:
        return hash_body(json.loads(raw.decode("utf-8")))
    except Exception:
        return hashlib.sha256(raw).hexdigest()


async def _idempotency_candidate(request: Request, prefix: str) -> Optional[dict]:
    path = request.url.path.rstrip("/") or "/"
    login_path = f"{prefix}/auth/login"
    if (
        request.method not in _IDEMPOTENT_METHODS
        or not path.startswith(f"{prefix}/")
        or path == login_path
    ):
        return None
    key = request.headers.get("Idempotency-Key")
    if not key or len(key) > 128:
        return None
    raw_token = request.cookies.get(SESSION_COOKIE)
    auth_header = request.headers.get("authorization", "")
    if not raw_token and auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    if not raw_token:
        return None
    db = db_module.SessionLocal()
    try:
        found = lookup_session(db, raw_token)
        if found is None:
            return None
        _, user = found
        user_id = user.id
        token = policy_token(db, user)
    finally:
        db.close()
    raw_body = await request.body()
    return {
        "user_id": user_id,
        "key": key,
        "operation": request_operation(request.method, path, token),
        "body_hash": _request_body_hash(raw_body),
    }


async def _acquire_idempotency(candidate: dict) -> dict:
    """Reserve the key or wait briefly for the request that owns it to finish."""
    deadline = time.monotonic() + WAIT_SECONDS
    attempts = 0
    while True:
        outcome = reserve_idempotency(
            candidate["user_id"], candidate["operation"], candidate["key"], candidate["body_hash"]
        )
        if outcome["state"] != "pending":
            return outcome
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL_SECONDS)
            check = inspect_idempotency(
                candidate["user_id"], candidate["operation"], candidate["key"], candidate["body_hash"]
            )
            if check["state"] in ("replay", "conflict"):
                return check
            if check["state"] == "pending":
                continue
            break
        if time.monotonic() >= deadline:
            return {"state": "in_progress"}
        attempts += 1
        if attempts >= 6:
            return {"state": "in_progress"}


def _release_candidate(candidate: dict) -> None:
    try:
        release_idempotency(
            candidate["user_id"], candidate["operation"], candidate["key"], candidate["body_hash"]
        )
    except Exception:
        logger.exception("Failed to release idempotency placeholder")


async def _finalize_idempotent_response(response, candidate: dict):
    status_code = response.status_code
    if not (200 <= status_code < 300):
        _release_candidate(candidate)
        return response
    media_type = (response.headers.get("content-type", "").split(";", 1)[0]).strip().lower()
    if media_type != "application/json":
        _release_candidate(candidate)
        return response
    content_length = response.headers.get("content-length")
    try:
        if content_length and int(content_length) > _IDEMPOTENCY_MAX_RESPONSE_BYTES:
            _release_candidate(candidate)
            return response
    except ValueError:
        pass
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk)
    body = b"".join(chunks)
    headers = {
        key: value
        for key, value in response.headers.items()
        if key.lower() not in ("content-length", "content-type")
    }
    rebuilt = Response(
        content=body,
        status_code=status_code,
        headers=headers,
        media_type=response.media_type,
        background=getattr(response, "background", None),
    )
    if len(body) > _IDEMPOTENCY_MAX_RESPONSE_BYTES or not body:
        _release_candidate(candidate)
        return rebuilt
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        _release_candidate(candidate)
        return rebuilt
    try:
        stored = complete_idempotency(
            candidate["user_id"],
            candidate["operation"],
            candidate["key"],
            candidate["body_hash"],
            status_code,
            payload,
        )
        if not stored:
            logger.warning("Idempotency placeholder was no longer pending when completing response")
    except Exception:
        logger.exception("Failed to persist idempotency response")
    return rebuilt


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Startup creation is explicit: production migrations remain the source of schema truth.
    if settings.auto_create:
        db_module.create_all()
    startup_seed = bool(settings.demo_data or settings.allow_default_admin or settings.admin_password)
    if not startup_seed:
        try:
            from .services import runtime_policy

            seed_db = db_module.SessionLocal()
            try:
                startup_seed = runtime_policy.demo_data_enabled(seed_db)
            finally:
                seed_db.close()
        except Exception:
            startup_seed = False
    if startup_seed:
        try:
            from .seed import run_seed

            run_seed()
        except Exception:
            # Never log credentials; record only a generic startup error.
            logger.exception("Database bootstrap/seed failed during startup")
            if settings.auto_create:
                raise
    if settings.auto_import_catalog:
        try:
            from .services.source_catalog import ensure_default_catalog

            summary = ensure_default_catalog()
            if summary and (summary.get("imported") or summary.get("reactivated")):
                logger.info(
                    "Source catalog bootstrap: imported=%s reactivated=%s skipped=%s",
                    summary.get("imported", 0),
                    summary.get("reactivated", 0),
                    summary.get("skipped", 0),
                )
        except Exception:
            logger.exception("Source catalog bootstrap failed during startup")
            if settings.auto_create:
                raise
    try:
        from .services.collect import backfill_missing_events

        backfilled_events = backfill_missing_events()
        if backfilled_events:
            logger.info("Backfilled %s events for previously ingested posts", backfilled_events)
    except Exception:
        logger.exception("Event backfill failed during startup")
        if settings.auto_create:
            raise
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    prefix = settings.api_prefix or "/api/v1"
    app = FastAPI(
        title="FSR API",
        description="Frontier Signal Radar API：可核查事件、证据、研究、协作与治理。",
        version=VERSION,
        lifespan=lifespan,
        docs_url=f"{prefix}/docs",
        redoc_url=f"{prefix}/redoc",
        openapi_url=f"{prefix}/openapi.json",
    )

    @app.middleware("http")
    async def trace_and_csrf(request: Request, call_next):
        started = time.perf_counter()
        incoming_trace = request.headers.get("X-Trace-Id") or request.headers.get("X-Request-Id")
        trace_id = incoming_trace[:64] if incoming_trace and all(c.isalnum() or c in "-_" for c in incoming_trace) else uuid.uuid4().hex[:16]
        request.state.trace_id = trace_id
        if request.method not in ("GET", "HEAD", "OPTIONS") and not _request_has_csrf_exemption(request):
            try:
                verify_csrf(request)
            except ApiError as exc:
                response = JSONResponse(status_code=exc.status_code, content=error_body(exc, trace_id))
                response.headers["X-Trace-Id"] = trace_id
                response.headers["X-Content-Type-Options"] = "nosniff"
                return response
        candidate = None
        try:
            candidate = await _idempotency_candidate(request, prefix)
        except Exception:
            logger.exception("Idempotency precheck failed traceId=%s", trace_id)
            response = _error_response(
                500,
                "IDEMPOTENCY_UNAVAILABLE",
                "幂等校验暂时不可用，请稍后重试。",
                request,
                retryable=True,
            )
        else:
            if candidate is None:
                response = await call_next(request)
            else:
                try:
                    outcome = await _acquire_idempotency(candidate)
                except Exception:
                    logger.exception("Idempotency reservation failed traceId=%s", trace_id)
                    response = _error_response(
                        500,
                        "IDEMPOTENCY_UNAVAILABLE",
                        "幂等校验暂时不可用，请稍后重试。",
                        request,
                        retryable=True,
                    )
                else:
                    state = outcome["state"]
                    if state == "reserved":
                        try:
                            response = await call_next(request)
                        except Exception:
                            _release_candidate(candidate)
                            raise
                        response = await _finalize_idempotent_response(response, candidate)
                    elif state == "replay":
                        response = JSONResponse(
                            status_code=int(outcome["status_code"]), content=outcome["payload"]
                        )
                        response.headers["Idempotency-Replayed"] = "true"
                    elif state == "conflict":
                        response = _error_response(
                            409,
                            "IDEMPOTENCY_KEY_REUSED",
                            "幂等键已用于不同请求。",
                            request,
                        )
                    else:
                        response = _error_response(
                            409,
                            "IDEMPOTENCY_REQUEST_IN_PROGRESS",
                            "相同幂等键的请求仍在处理中，请稍后重试。",
                            request,
                            retryable=True,
                        )
                        response.headers["Retry-After"] = "1"
        response.headers["X-Trace-Id"] = trace_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Response-Time-Ms"] = f"{(time.perf_counter() - started) * 1000:.1f}"
        return response

    # CORS is outermost so preflight works before CSRF middleware.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "Idempotency-Key", "X-Trace-Id", "X-Request-Id"],
        expose_headers=["X-Trace-Id", "X-Response-Time-Ms", "Content-Disposition"],
    )

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content=error_body(exc, _trace_id(request)))

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        field_errors = []
        for err in exc.errors():
            loc = list(err.get("loc") or [])
            if loc and loc[0] in ("body", "query", "path", "header", "cookie"):
                loc = loc[1:]
            field = ".".join(str(part) for part in loc) or "request"
            field_errors.append({"field": field, "message": str(err.get("msg") or "参数无效。"), "code": str(err.get("type") or "invalid")})
        err = ApiError(422, "VALIDATION_ERROR", "请求参数校验失败。", field_errors)
        return JSONResponse(status_code=422, content=error_body(err, _trace_id(request)))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        code_map = {404: ("NOT_FOUND", "内容不可用或无权访问。"), 405: ("METHOD_NOT_ALLOWED", "请求方法不被允许。")}
        code, message = code_map.get(exc.status_code, (f"HTTP_{exc.status_code}", "请求未能完成。"))
        if exc.status_code >= 500:
            message = "服务暂时不可用，请稍后重试。"
        return _error_response(exc.status_code, code, message, request, retryable=exc.status_code >= 500)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        # Log server-side with trace id; never leak stack traces, SQL, or secrets in the response.
        logger.exception("Unhandled API error traceId=%s", _trace_id(request))
        return _error_response(500, "INTERNAL_ERROR", "服务暂时不可用，请稍后重试。", request, retryable=True)

    def _health_payload() -> dict:
        return {
            "status": "ok",
            "service": "fsr-api",
            "version": VERSION,
            "time": db_module.utcnow().isoformat(),
        }

    def _ready_response() -> JSONResponse:
        settings_now = get_settings()
        checks = {}
        ok = True
        try:
            session = db_module.SessionLocal()
            try:
                session.execute(text("SELECT 1"))
                checks["database"] = {"status": "ok", "kind": settings_now.database_kind}
            finally:
                session.close()
        except Exception:
            ok = False
            checks["database"] = {"status": "error", "kind": settings_now.database_kind}
        redis_status = "not_configured"
        if settings_now.redis_url:
            try:
                import redis

                client = redis.Redis.from_url(settings_now.redis_url, socket_connect_timeout=0.2, socket_timeout=0.2)
                client.ping()
                redis_status = "ok"
            except Exception:
                redis_status = "unavailable"
        checks["redis"] = {"status": redis_status, "optional": True}
        model_configured = bool(settings_now.model_enabled and settings_now.model_provider and settings_now.model_name)
        checks["model"] = {
            "status": "configured" if model_configured else "degraded",
            "mode": settings_now.model_name if model_configured else "offline-rules",
            "degraded": not model_configured,
            "message": None if model_configured else "模型未配置，智能分析将使用离线规则降级。",
        }
        payload = {
            "status": "ready" if ok else "not_ready",
            "service": "fsr-api",
            "version": VERSION,
            "time": db_module.utcnow().isoformat(),
            "checks": checks,
            "degraded": (not model_configured) or redis_status != "ok",
        }
        return JSONResponse(status_code=200 if ok else 503, content=payload)

    @app.get("/health", include_in_schema=False)
    @app.get(f"{prefix}/health", include_in_schema=False)
    def health():
        return _health_payload()

    @app.get("/ready", include_in_schema=False)
    @app.get(f"{prefix}/ready", include_in_schema=False)
    def ready():
        return _ready_response()

    from .routers import auth, collaboration, events, governance, ops_extra, polling, profiles_answers, reports, research, rules_inbox, search_personal, sources, submissions

    for module in (auth, sources, polling, events, search_personal, research, profiles_answers, rules_inbox, collaboration, reports, ops_extra, governance, submissions):
        app.include_router(module.router, prefix=prefix)

    return app


app = create_app()
