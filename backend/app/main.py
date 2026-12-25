from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import logging
from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.config import get_settings, validate_startup_config
from app.core.observability import ObservabilityMiddleware, configure_logging, metrics
from app.core.realtime import realtime_manager
from app.core.requests import BodyLimitMiddleware
import app.database as app_database
from app.models import Workspace
from app.routers import (
    attachments,
    auth,
    bridge,
    catch_up,
    chat,
    device_agents,
    focus_feed,
    live_rooms,
    mcp_registry,
    mcp_server,
    meetings,
    query,
    realtime,
    stream,
    tasks,
    work_nodes,
    workspace,
)
from app.seed import seed_database

logger = logging.getLogger("decisioncontext.app")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    validate_startup_config(settings)
    if settings.is_production and not (settings.settings_encryption_key or "").strip():
        logger.warning(
            "SETTINGS_ENCRYPTION_KEY is not set; workspace secrets are encrypted with a key "
            "derived from AUTH_SECRET_KEY, so rotating AUTH_SECRET_KEY makes them unreadable."
        )

    if settings.auto_create_tables:
        await app_database.init_db()

    if settings.enable_sample_workspace:
        async with app_database.AsyncSessionLocal() as db:
            try:
                await seed_database(db)
            except IntegrityError:
                # Every server process seeds at startup; another one may have got there first.
                await db.rollback()
                if await db.get(Workspace, "ws-vektor") is None:
                    raise

    await realtime_manager.start()
    logger.info(
        "DecisionContext backend started (env=%s, sample_workspace=%s, storage=%s)",
        settings.app_env,
        settings.enable_sample_workspace,
        settings.storage_backend,
    )
    try:
        yield
    finally:
        await realtime_manager.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(
        title=settings.app_name,
        version="0.4.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Actor-Id",
            "X-Bridge-Secret",
            "X-Requested-With",
            "X-Request-Id",
            "MCP-Protocol-Version",
            "Mcp-Session-Id",
        ],
    )
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(ObservabilityMiddleware)

    # Input the database refuses is the caller's mistake, not a crash. (An unhandled error also
    # closes the connection the frontend proxy reuses, so someone else's next request would fail.)
    @app.exception_handler(DataError)
    async def _bad_data(_request: Request, exc: DataError) -> JSONResponse:
        logger.warning("Database refused a value: %s", exc.orig)
        return JSONResponse(
            {"detail": "Some text is too long or contains characters that cannot be stored."}, status_code=422
        )

    @app.exception_handler(IntegrityError)
    async def _conflicting_data(_request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("Database constraint failed: %s", exc.orig)
        return JSONResponse(
            {"detail": "This conflicts with existing data, or refers to something that no longer exists."},
            status_code=409,
        )

    app.include_router(auth.router)
    app.include_router(workspace.router)
    app.include_router(work_nodes.router)
    app.include_router(catch_up.router)
    app.include_router(attachments.router)
    app.include_router(stream.router)
    app.include_router(focus_feed.router)
    app.include_router(tasks.router)
    app.include_router(live_rooms.router)
    app.include_router(bridge.router)
    app.include_router(query.router)
    app.include_router(mcp_registry.router)
    app.include_router(mcp_server.router)
    app.include_router(device_agents.router)
    app.include_router(chat.router)
    app.include_router(meetings.router)
    app.include_router(realtime.router)

    @app.get("/api/health")
    async def health_check():
        return {
            "status": "ok",
            "service": "decisioncontext-backend",
            "llm_provider": get_settings().ai_provider,
        }

    @app.get("/api/ready")
    async def readiness_check():
        try:
            async with app_database.AsyncSessionLocal() as db:
                await db.execute(text("SELECT 1"))
        except Exception as exc:
            logger.warning("Readiness DB check failed: %s", exc)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "db": "error"},
            )

        redis_status = "disabled"
        redis_url = (get_settings().redis_url or "").strip()
        if redis_url:
            r = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)
            try:
                await r.ping()
                redis_status = "ok"
            except Exception as exc:
                logger.warning("Readiness Redis check failed: %s", exc)
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"status": "not_ready", "db": "ok", "redis": "error"},
                )
            finally:
                await r.aclose()

        return {"status": "ready", "db": "ok", "redis": redis_status}

    @app.get("/metrics")
    async def prometheus_metrics(authorization: str | None = Header(default=None)):
        settings = get_settings()
        expected = (settings.metrics_token or "").strip()
        if not expected and settings.is_production:
            # Production metrics are opt-in: set METRICS_TOKEN to expose them.
            raise HTTPException(status_code=404, detail="Not Found")
        if expected:
            provided = ""
            if authorization and authorization.strip().lower().startswith("bearer "):
                provided = authorization.strip()[7:].strip()
            if not provided or not hmac.compare_digest(
                provided.encode("utf-8"), expected.encode("utf-8")
            ):
                raise HTTPException(status_code=401, detail="Unauthorized metrics request")
        return PlainTextResponse(
            metrics.render_prometheus(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    return app


app = create_app()
