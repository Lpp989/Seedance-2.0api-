from __future__ import annotations

from typing import Any, Protocol

import httpx

from app.observability import sanitize_payload


class AlertSink(Protocol):
    async def report(self, payload: dict[str, Any]) -> None: ...


class NullAlertSink:
    async def report(self, payload: dict[str, Any]) -> None:
        return None


class WebhookAlertSink:
    def __init__(self, url: str):
        self.url = url

    async def report(self, payload: dict[str, Any]) -> None:
        sanitized = sanitize_payload(payload)
        async with httpx.AsyncClient(timeout=3, follow_redirects=False) as client:
            await client.post(self.url, json=sanitized)


def build_alert_sink(url: str) -> AlertSink:
    return WebhookAlertSink(url) if url else NullAlertSink()
