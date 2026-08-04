from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Gauge, Histogram, multiprocess


HTTP_REQUESTS = Counter(
    "seedance_http_requests_total",
    "HTTP requests handled by the web service.",
    ("method", "route", "status"),
)
HTTP_ERRORS = Counter(
    "seedance_http_errors_total",
    "HTTP responses with a 4xx or 5xx status.",
    ("route", "status"),
)
HTTP_LATENCY = Histogram(
    "seedance_http_request_duration_seconds",
    "HTTP request duration.",
    ("method", "route"),
)
TASK_QUEUE = Gauge(
    "seedance_task_queue",
    "Tasks grouped by current state.",
    ("status",),
    multiprocess_mode="livemostrecent",
)
WORKER_LEASES = Counter("seedance_worker_leases_total", "Task leases claimed by workers.", ("outcome",))
WORKER_TASKS = Counter("seedance_worker_tasks_total", "Worker task processing outcomes.", ("outcome", "provider"))
WORKER_UP = Gauge(
    "seedance_worker_up",
    "Whether the independent Worker event loop has started.",
    multiprocess_mode="livemostrecent",
)
WORKER_TASK_LATENCY = Histogram(
    "seedance_worker_task_duration_seconds", "Time spent processing one worker lease.", ("provider",)
)
DB_POOL_CHECKED_OUT = Gauge(
    "seedance_db_pool_checked_out",
    "Checked-out SQLAlchemy connections.",
    multiprocess_mode="livesum",
)
DEPENDENCY_UP = Gauge(
    "seedance_dependency_up",
    "Dependency health at scrape time.",
    ("dependency",),
    multiprocess_mode="livemostrecent",
)
STORAGE_WRITABLE = Gauge(
    "seedance_storage_writable",
    "Whether the configured local storage is writable.",
    multiprocess_mode="livemostrecent",
)
STORAGE_TOTAL_BYTES = Gauge(
    "seedance_storage_total_bytes",
    "Total bytes on the configured local storage filesystem.",
    multiprocess_mode="livemostrecent",
)
STORAGE_FREE_BYTES = Gauge(
    "seedance_storage_free_bytes",
    "Free bytes on the configured local storage filesystem.",
    multiprocess_mode="livemostrecent",
)
STORAGE_FREE_RATIO = Gauge(
    "seedance_storage_free_ratio",
    "Fraction of bytes free on the configured local storage filesystem.",
    multiprocess_mode="livemostrecent",
)


def metrics_registry() -> CollectorRegistry:
    """Return an aggregate registry when a container runs multiple processes."""
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return registry
    return REGISTRY


_SENSITIVE = re.compile(
    r"(?i)(authorization|cookie|set-cookie|api[_-]?key|refresh[_-]?token|access[_-]?token|password)"
    r"\s*[:=]\s*([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_SIGNED_URL = re.compile(r"https?://[^\s]+(?:signature|token|x-oss-signature|x-amz-signature)=[^\s]+", re.I)
_SENSITIVE_KEY = re.compile(
    r"(?i)(authorization|cookie|api[_-]?key|secret|password|refresh[_-]?token|access[_-]?token|"
    r"prompt|media(?:_url)?|signed_url|video_url|image_url|audio_url)"
)


def redact_text(value: object, *, limit: int = 1000) -> str:
    text = str(value)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _SENSITIVE.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    text = _SIGNED_URL.sub("[REDACTED_URL]", text)
    return text[:limit]


def hash_user_id(user_id: object | None) -> str | None:
    if user_id is None:
        return None
    return hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:16]


def sanitize_payload(value: Any) -> Any:
    """Recursively prepare a small diagnostic payload for an external sink."""
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if _SENSITIVE_KEY.search(str(key)) else sanitize_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_payload(item) for item in value]
    return redact_text(value, limit=500)


class SensitiveDataFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {key: redact_text(value) for key, value in record.args.items()}
            else:
                record.args = tuple(redact_text(value) for value in record.args)
        return True


class JSONLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage(), limit=4000),
        }
        for field in ("request_id", "user_id", "task_id", "provider", "latency_ms", "method", "path", "status"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
