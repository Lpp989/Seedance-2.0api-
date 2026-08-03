from __future__ import annotations

import hmac
import os
import shutil
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import APIError
from app.db import get_db_session
from app.db.models import Task
from app.observability import (
    DB_POOL_CHECKED_OUT,
    DEPENDENCY_UP,
    STORAGE_FREE_BYTES,
    STORAGE_FREE_RATIO,
    STORAGE_TOTAL_BYTES,
    STORAGE_WRITABLE,
    TASK_QUEUE,
    metrics_registry,
)


router = APIRouter(tags=["operations"])


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request, session: Annotated[AsyncSession, Depends(get_db_session)]) -> Response:
    settings = request.app.state.settings
    if not settings.METRICS_ENABLED:
        raise APIError(404, "metrics_disabled", "监控端点未启用。")
    expected = settings.METRICS_BEARER_TOKEN
    supplied = request.headers.get("authorization", "")
    if expected and not hmac.compare_digest(supplied, f"Bearer {expected}"):
        raise APIError(401, "metrics_auth_required", "监控凭据无效。")

    rows = await session.execute(select(Task.status, func.count(Task.id)).group_by(Task.status))
    observed = {status: int(count) for status, count in rows}
    for status in ("submitting", "queued", "running", "finalizing", "succeeded", "failed"):
        TASK_QUEUE.labels(status).set(observed.get(status, 0))
    try:
        pool = request.app.state.database.engine.pool
        checked_out = pool.checkedout() if hasattr(pool, "checkedout") else 0
        DB_POOL_CHECKED_OUT.set(checked_out)
        DEPENDENCY_UP.labels("database").set(1)
    except Exception:
        DEPENDENCY_UP.labels("database").set(0)
    try:
        DEPENDENCY_UP.labels("redis").set(1 if await request.app.state.redis.ping() else 0)
    except Exception:
        DEPENDENCY_UP.labels("redis").set(0)
    writable = os.access(settings.OUTPUT_DIR, os.W_OK)
    STORAGE_WRITABLE.set(1 if writable else 0)
    try:
        usage = shutil.disk_usage(settings.OUTPUT_DIR)
        STORAGE_TOTAL_BYTES.set(usage.total)
        STORAGE_FREE_BYTES.set(usage.free)
        STORAGE_FREE_RATIO.set(usage.free / usage.total if usage.total else 0)
        DEPENDENCY_UP.labels("storage").set(1 if writable else 0)
    except OSError:
        STORAGE_TOTAL_BYTES.set(0)
        STORAGE_FREE_BYTES.set(0)
        STORAGE_FREE_RATIO.set(0)
        DEPENDENCY_UP.labels("storage").set(0)
    return Response(generate_latest(metrics_registry()), media_type=CONTENT_TYPE_LATEST)
