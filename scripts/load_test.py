"""Dependency-free staging load smoke for login, lists, upload and task polling."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import statistics
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass

import httpx


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@dataclass
class Sample:
    operation: str
    latency: float
    status: int


async def measured(operation: str, awaitable) -> Sample:
    started = time.perf_counter()
    response = await awaitable
    return Sample(operation, time.perf_counter() - started, response.status_code)


async def bounded(semaphore: asyncio.Semaphore, operation: str, factory) -> Sample:
    async with semaphore:
        return await measured(operation, factory())


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(len(ordered) * fraction + 0.999) - 1))]


async def run(args: argparse.Namespace) -> dict:
    password = os.getenv("LOAD_TEST_PASSWORD", "")
    if not password:
        raise RuntimeError("LOAD_TEST_PASSWORD is required and must not be passed on the command line")
    origin = args.base_url.rstrip("/")
    timeout = httpx.Timeout(30)
    samples: list[Sample] = []
    started = time.perf_counter()
    async with httpx.AsyncClient(base_url=origin, timeout=timeout, headers={"Origin": origin}) as client:
        for _ in range(args.login_requests):
            samples.append(await measured("login", client.post(
                "/api/auth/login", json={"identifier": args.identifier, "password": password}
            )))
        if not samples or samples[-1].status != 200:
            raise RuntimeError(f"load-test login failed with status {samples[-1].status if samples else 'none'}")

        semaphore = asyncio.Semaphore(args.concurrency)
        task_id = args.task_id or str(uuid.uuid4())
        operations = []
        for _ in range(args.list_requests):
            operations.extend([
                bounded(semaphore, "task_list", lambda: client.get("/api/tasks")),
                bounded(semaphore, "media_list", lambda: client.get("/api/media/library")),
            ])
        for _ in range(args.poll_requests):
            operations.append(bounded(
                semaphore, "task_poll", lambda: client.get(f"/api/check_status/{task_id}")
            ))
        for number in range(args.upload_requests):
            operations.append(bounded(
                semaphore, "upload",
                lambda number=number: client.post(
                    "/api/upload", files={"file": (f"load-{number}.png", PNG, "image/png")}
                ),
            ))
        samples.extend(await asyncio.gather(*operations))

    grouped: dict[str, list[Sample]] = defaultdict(list)
    for sample in samples:
        grouped[sample.operation].append(sample)
    accepted = {
        "login": {200}, "task_list": {200}, "media_list": {200},
        "task_poll": {200, 404}, "upload": {200},
    }
    errors = [sample for sample in samples if sample.status not in accepted[sample.operation]]
    elapsed = time.perf_counter() - started
    operations_report = {}
    for name, values in grouped.items():
        latencies = [item.latency for item in values]
        operations_report[name] = {
            "count": len(values), "p50_ms": round(statistics.median(latencies) * 1000, 2),
            "p95_ms": round(percentile(latencies, 0.95) * 1000, 2), "max_ms": round(max(latencies) * 1000, 2),
            "statuses": {str(code): sum(item.status == code for item in values) for code in sorted({item.status for item in values})},
        }
    report = {
        "concurrency": args.concurrency, "elapsed_seconds": round(elapsed, 2),
        "requests_per_second": round(len(samples) / elapsed, 2), "operations": operations_report,
        "error_count": len(errors),
        "recommended_baseline": {"web_workers": 2, "db_pool_size_per_worker": 10, "db_max_overflow_per_worker": 20, "worker_replicas": 1},
    }
    max_p95 = max(item["p95_ms"] for item in operations_report.values())
    report["gate"] = {"max_p95_ms": max_p95, "limit_ms": args.p95_limit_ms, "passed": not errors and max_p95 <= args.p95_limit_ms}
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--identifier", required=True)
    parser.add_argument("--task-id")
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--login-requests", type=int, default=5)
    parser.add_argument("--list-requests", type=int, default=25)
    parser.add_argument("--poll-requests", type=int, default=50)
    parser.add_argument("--upload-requests", type=int, default=5)
    parser.add_argument("--p95-limit-ms", type=float, default=2000)
    args = parser.parse_args()
    report = asyncio.run(run(args))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["gate"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
