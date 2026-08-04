from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request) -> JSONResponse:
    checks: dict[str, dict[str, str]] = {}
    healthy = True

    for name, dependency in (
        ("database", request.app.state.database),
        ("redis", request.app.state.redis),
    ):
        try:
            await dependency.ping()
            checks[name] = {"status": "ok"}
        except Exception as exc:
            healthy = False
            checks[name] = {"status": "error", "error_type": type(exc).__name__}

    output_path = Path(request.app.state.settings.OUTPUT_DIR)
    try:
        output_path.mkdir(parents=True, exist_ok=True)
        probe = output_path / ".readiness"
        probe.touch(exist_ok=True)
        probe.unlink(missing_ok=True)
        checks["storage"] = {"status": "ok"}
    except OSError as exc:
        healthy = False
        checks["storage"] = {"status": "error", "error_type": type(exc).__name__}

    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ready" if healthy else "not_ready", "checks": checks},
    )
