from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.dailylogger import get_logger
from app.observability import HTTP_ERRORS, HTTP_LATENCY, HTTP_REQUESTS, hash_user_id


logger = get_logger("seedance.http")
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")


class BodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = 0
        if declared > self.max_bytes:
            await self._reject(send)
            return
        seen = 0

        async def limited_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    raise BodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except BodyTooLarge:
            await self._reject(send)

    @staticmethod
    async def _reject(send: Send) -> None:
        body = b'{"error":{"code":"request_too_large","message":"request body too large","details":{}}}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


class SecurityAndObservabilityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, settings: Settings):
        super().__init__(app)
        self.settings = settings
        self.semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid.uuid4())
        request.state.request_id = request_id
        start = time.perf_counter()
        acquired = False
        try:
            if self.settings.WRITE_FREEZE_ENABLED and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                response = JSONResponse(
                    status_code=503,
                    content={
                        "error": {
                            "code": "write_freeze_enabled", "message": "服务正在执行维护，只读访问仍可用。",
                            "request_id": request_id, "details": {},
                        }
                    },
                )
            else:
                await asyncio.wait_for(self.semaphore.acquire(), timeout=1)
                acquired = True
                async with asyncio.timeout(self.settings.REQUEST_TIMEOUT_SECONDS):
                    response = await call_next(request)
        except TimeoutError:
            response = JSONResponse(
                status_code=504,
                content={"error": {"code": "request_timeout", "message": "请求处理超时。", "request_id": request_id, "details": {}}},
            )
        finally:
            if acquired:
                self.semaphore.release()

        elapsed = time.perf_counter() - start
        route = getattr(request.scope.get("route"), "path", request.url.path)
        status = str(response.status_code)
        HTTP_REQUESTS.labels(request.method, route, status).inc()
        HTTP_LATENCY.labels(request.method, route).observe(elapsed)
        if response.status_code >= 400:
            HTTP_ERRORS.labels(route, status).inc()
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
            "form-action 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob:; "
            "media-src 'self' blob:; connect-src 'self'"
        )
        if self.settings.APP_ENV == "production" and self.settings.SECURITY_HSTS_SECONDS:
            response.headers["Strict-Transport-Security"] = (
                f"max-age={self.settings.SECURITY_HSTS_SECONDS}; includeSubDomains"
            )
        if request.url.path == "/login" or request.url.path.startswith("/api/auth"):
            response.headers["Cache-Control"] = "no-store"
        logger.info(
            "request completed",
            extra={
                "request_id": request_id,
                "user_id": hash_user_id(getattr(request.state, "current_user_id", None)),
                "latency_ms": round(elapsed * 1000, 2),
                "method": request.method,
                "path": route,
                "status": response.status_code,
            },
        )
        return response
