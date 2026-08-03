from __future__ import annotations

import asyncio
import argparse
from pathlib import Path

from prometheus_client import start_http_server

from app.config import load_settings
from app.core.redis import RedisManager
from app.db import DatabaseManager


async def healthcheck() -> int:
    settings = load_settings()
    database = DatabaseManager(settings)
    redis = RedisManager(settings.REDIS_URL)
    try:
        if not await database.ping() or not await redis.ping():
            return 1
        output = Path(settings.OUTPUT_DIR)
        return 0 if output.is_dir() and output.exists() else 1
    except Exception:
        return 1
    finally:
        await database.dispose()
        await redis.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args()
    if args.healthcheck:
        raise SystemExit(asyncio.run(healthcheck()))
    settings = load_settings()
    from app.observability import WORKER_UP, metrics_registry
    from app.worker import WorkerService

    WORKER_UP.set(1)
    start_http_server(settings.WORKER_METRICS_PORT, addr="0.0.0.0", registry=metrics_registry())
    asyncio.run(WorkerService(settings).run())
