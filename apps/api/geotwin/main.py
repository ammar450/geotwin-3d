"""FastAPI application."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import Field
from sqlalchemy import text

from . import __version__, basemaps
from .ai.assistant import TOOLS as AI_TOOLS
from .ai.assistant import ask
from .ai.providers import configured_provider
from .config import get_settings
from .db import SessionLocal
from .logs import configure_logging
from .routers import accounts, analysis, assets, datasets, inspections, ogc
from .routers.accounts import Body
from .security import Db, Viewer, client_ip, limiter
from .storage import root

log = logging.getLogger("geotwin.api")
REQUESTS = Counter("geotwin_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("geotwin_request_seconds", "HTTP latency", ["route"])
SAFE = ("GET", "HEAD", "OPTIONS")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    root().mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="GeoTwin 3D API",
    version=__version__,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.middleware("http")
async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Request id, CSRF check, rate limit, security headers, metrics and access log."""
    started = time.perf_counter()
    rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=rid)
    response: Response
    if request.method not in SAFE and request.headers.get("x-geotwin") != "1":
        # Browsers cannot send a custom header cross-site without a CORS preflight.
        response = JSONResponse({"detail": "Missing X-GeoTwin header"}, 403)
    elif not limiter.hit(f"api:{client_ip(request)}", get_settings().api_requests_per_minute):
        response = JSONResponse({"detail": "Too many requests"}, 429, {"Retry-After": "60"})
    else:
        response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "unmatched")
    took = time.perf_counter() - started
    REQUESTS.labels(request.method, route, response.status_code).inc()
    LATENCY.labels(route).observe(took)
    response.headers["X-Request-ID"] = rid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith("/api/docs"):
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    response.headers.setdefault("Cache-Control", "no-store")
    if response.status_code >= 400 or took > 1 or request.method not in SAFE:
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round(took * 1000, 1),
            },
        )
    return response


if get_settings().cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-GeoTwin"],
    )


@app.exception_handler(ValueError)
async def value_error(_: Request, e: ValueError) -> JSONResponse:
    """Domain code reports user-correctable problems as ValueError."""
    return JSONResponse({"detail": str(e)}, 422)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, e: RequestValidationError) -> JSONResponse:
    parts = []
    for x in e.errors():
        where = ".".join(str(p) for p in x["loc"][1:])
        parts.append(f"{where}: {x['msg'].removeprefix('Value error, ')}" if where else x["msg"])
    # OGC API Features asks for 400 where the rest of this API answers 422.
    code = 400 if request.url.path.startswith("/api/ogc/") else 422
    return JSONResponse({"detail": "; ".join(parts[:10])}, code)


@app.get("/api/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/api/health/ready", tags=["health"])
def ready() -> JSONResponse:
    checks: dict[str, Any] = {}
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT postgis_version()"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "unavailable"
    try:
        import redis

        redis.Redis.from_url(
            get_settings().broker_url, socket_timeout=1, socket_connect_timeout=1
        ).ping()
        checks["queue"] = "ok"
    except Exception:
        checks["queue"] = "unavailable"
    probe = root() / f".probe-{uuid.uuid4().hex}"
    try:
        probe.touch()
        probe.unlink()
        checks["storage"] = "ok"
    except OSError:
        checks["storage"] = "unavailable"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if ok else "degraded", "checks": checks}, 200 if ok else 503
    )


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Prometheus metrics. The bundled gateway does not forward this path."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class Question(Body):
    question: str = Field(min_length=2, max_length=1000)
    boundary: dict[str, Any] | None = None


@app.get("/api/projects/{pid}/assistant", tags=["assistant"])
def assistant_info(a: Viewer) -> dict[str, Any]:
    p = configured_provider()
    return {
        "model": p.name if p else None,
        "tools": [{"key": k, "description": d} for k, (d, _, _) in AI_TOOLS.items()],
    }


@app.post("/api/projects/{pid}/assistant", tags=["assistant"])
def assistant(a: Viewer, body: Question, db: Db) -> dict[str, Any]:
    if not limiter.hit(f"ai:{a.user.id}", 30):
        raise HTTPException(429, "Too many questions. Wait a minute.")
    return ask(db, a.project, body.question, body.boundary)


for r, tag in (
    (accounts.router, "accounts"),
    (datasets.catalog, "catalog"),
    (datasets.router, "datasets"),
    (assets.router, "assets"),
    (inspections.router, "inspections"),
    (analysis.router, "analysis"),
    (basemaps.router, "basemaps"),
    (ogc.keys, "OGC API Features"),
    (ogc.router, "OGC API Features"),
):
    app.include_router(r, prefix="/api", tags=[tag])
