from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import Settings


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class OriginValidationMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, settings: Settings):
        super().__init__(app)
        self.settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            candidate = origin or (referer.rstrip("/") if referer else None)
            allowed = any(
                candidate == expected or (candidate and candidate.startswith(expected + "/"))
                for expected in self.settings.allowed_origins
            )
            if (self.settings.APP_ENV == "production" or candidate) and not allowed:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "origin_not_allowed",
                            "message": "请求来源不受信任。",
                            "request_id": request.headers.get("X-Request-ID", ""),
                            "details": {},
                        }
                    },
                )
        return await call_next(request)
