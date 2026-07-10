"""FastAPI application assembly: middleware, routers, health, metrics, errors."""
import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)
from sqlalchemy import text

from app.api.v1 import (
    ai_models,
    audits,
    auth,
    drafts,
    duplicates,
    exports,
    generation,
    handles,
    imports,
    products,
    prompts,
    reports,
    shopify_push,
    smart_worker,
    stores,
    system,
    users,
)
from app.core.config import settings
from app.core.logging import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)

if settings.sentry_dsn:
    import sentry_sdk
    sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.app_env,
                    traces_sample_rate=0.05)

REQUEST_COUNT = Counter(
    "http_requests_total", "HTTP requests", ["method", "route", "status"]
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds", "Request latency", ["method", "route"]
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("api_starting", env=settings.app_env)
    yield
    from app.db.session import async_engine
    await async_engine.dispose()
    logger.info("api_stopped")


app = FastAPI(
    title="Catalyst — AI E-commerce Content Optimization Platform",
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)


@app.middleware("http")
async def observability_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    structlog.contextvars.bind_contextvars(request_id=request_id)
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled_error", path=request.url.path)
        REQUEST_COUNT.labels(request.method, request.url.path, 500).inc()
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error",
                               "message": "An internal error occurred.",
                               "request_id": request_id}},
        )
    finally:
        structlog.contextvars.clear_contextvars()
    duration = time.monotonic() - start
    route = request.scope.get("route")
    route_path = getattr(route, "path", request.url.path)
    if settings.metrics_enabled:
        REQUEST_COUNT.labels(request.method, route_path, response.status_code).inc()
        REQUEST_LATENCY.labels(request.method, route_path).observe(duration)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"error": {"code": "validation_error",
                           "message": "Request validation failed.",
                           "details": jsonable_encoder(exc.errors())}},
    )


# ── Health ───────────────────────────────────────────────────────────────────

@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok", "service": "catalyst-api"}


@app.get("/health/deep", tags=["health"])
async def health_deep():
    from app.api.deps import get_redis
    from app.db.session import AsyncSessionLocal

    checks: dict = {}
    healthy = True
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {str(exc)[:200]}"
        healthy = False
    try:
        await get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {str(exc)[:200]}"
        healthy = False
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "checks": checks},
    )


@app.get("/metrics", include_in_schema=False)
async def metrics():
    if not settings.metrics_enabled:
        return PlainTextResponse("metrics disabled", status_code=404)
    return PlainTextResponse(generate_latest().decode(), media_type=CONTENT_TYPE_LATEST)


# ── Routers ──────────────────────────────────────────────────────────────────

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(stores.router)
app.include_router(stores.webhook_router)
app.include_router(imports.router)
app.include_router(products.router)
app.include_router(audits.router)
app.include_router(generation.router)
app.include_router(drafts.router)
app.include_router(duplicates.router)
app.include_router(handles.router)
app.include_router(exports.router)
app.include_router(shopify_push.router)
app.include_router(ai_models.router)
app.include_router(prompts.router)
app.include_router(prompts.guidelines_router)
app.include_router(smart_worker.router)
app.include_router(reports.router)
app.include_router(system.router)
