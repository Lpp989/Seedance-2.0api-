from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import database as legacy_database
from app.api.deps import get_current_user
from app.api.errors import APIError
from app.alerts import AlertSink, build_alert_sink
from app.api.routers import admin_router, auth_router, conversations_router, credentials_router, health_router, media_router, metrics_router, tasks_router
from app.config import Settings, load_settings
from app.core.redis import RedisManager
from app.core.csrf import OriginValidationMiddleware
from app.core.cookies import clear_auth_cookies
from app.core.http_security import BodyTooLarge, RequestBodyLimitMiddleware, SecurityAndObservabilityMiddleware
from app.dailylogger import daily_logger
from app.db import DatabaseManager
from app.routers import business_router, page_router


logger = daily_logger.get_logger()
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def create_app(
    app_settings: Settings | None = None,
    *,
    database_manager: Any | None = None,
    redis_manager: Any | None = None,
    alert_sink: AlertSink | None = None,
) -> FastAPI:
    configured = app_settings or load_settings()
    database = database_manager or DatabaseManager(configured)
    redis = redis_manager or RedisManager(configured.REDIS_URL)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configured.ensure_runtime_directories()
        if configured.use_legacy_sqlite:
            legacy_database.DB_PATH = configured.SQLITE_DB_PATH
            await legacy_database.init_db()
            (Path(configured.OUTPUT_DIR) / "users").mkdir(parents=True, exist_ok=True)

        try:
            yield
        finally:
            await database.dispose()
            await redis.close()

    app = FastAPI(
        title=configured.APP_NAME,
        description="AI 视频生成工作台",
        lifespan=lifespan,
    )
    app.state.settings = configured
    app.state.database = database
    app.state.redis = redis
    app.state.alert_sink = alert_sink or build_alert_sink(configured.ERROR_ALERT_WEBHOOK_URL)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=configured.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
    )
    app.add_middleware(OriginValidationMiddleware, settings=configured)
    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_bytes=configured.MAX_REQUEST_BODY_MB * 1024 * 1024,
    )
    app.add_middleware(SecurityAndObservabilityMiddleware, settings=configured)

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
        response = JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": getattr(request.state, "request_id", ""),
                    "details": exc.details,
                }
            },
        )
        if exc.code in {"invalid_refresh_token", "refresh_token_replayed"}:
            clear_auth_cookies(response, configured)
        return response

    @app.exception_handler(BodyTooLarge)
    async def body_too_large_handler(request: Request, _exc: BodyTooLarge) -> JSONResponse:
        return JSONResponse(
            status_code=413,
            content={
                "error": {
                    "code": "request_too_large",
                    "message": "请求体超过服务端上限。",
                    "request_id": getattr(request.state, "request_id", ""),
                    "details": {},
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        logger.exception(
            "未处理的服务端异常: method=%s path=%s",
            request.method,
            request.url.path,
        )
        try:
            await request.app.state.alert_sink.report(
                {
                    "event": "unhandled_exception",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "exception_type": type(exc).__name__,
                }
            )
        except Exception:
            logger.warning("error alert delivery failed", extra={"request_id": request_id})
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "服务器内部错误。",
                    "request_id": request_id,
                    "details": {},
                }
            },
        )

    app.mount(
        "/static",
        StaticFiles(directory=PROJECT_ROOT / "app" / "static"),
        name="static",
    )
    output_dir = Path(configured.OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = PROJECT_ROOT / "data"
    if data_dir.is_dir():
        app.mount("/data", StaticFiles(directory=data_dir), name="data")

    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(page_router)
    app.include_router(conversations_router)
    app.include_router(media_router)
    app.include_router(credentials_router)
    app.include_router(tasks_router)
    app.include_router(business_router, dependencies=[Depends(get_current_user)])
    return app
