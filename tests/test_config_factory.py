from __future__ import annotations

import tempfile
import unittest
from unittest.mock import AsyncMock

import httpx
from fastapi import Response
from pydantic import ValidationError

from app.config import load_settings
from app.core.cookies import set_auth_cookies
from app.factory import create_app


class FakeDependency:
    def __init__(self, healthy: bool = True):
        self.healthy = healthy
        self.dispose = AsyncMock()
        self.close = AsyncMock()

    async def ping(self) -> bool:
        if not self.healthy:
            raise ConnectionError("unavailable")
        return True


class ProductionConfigTests(unittest.TestCase):
    def test_production_rejects_weak_defaults(self):
        with self.assertRaises(ValidationError) as caught:
            load_settings(
                APP_ENV="production",
                DATABASE_URL="sqlite+aiosqlite:///data/app.db",
                JWT_SECRET_KEY="short",
                ENCRYPTION_KEY="invalid",
                ALLOWED_ORIGINS="*",
                START_EMBEDDED_WORKER=True,
            )
        message = str(caught.exception)
        self.assertIn("DATABASE_URL", message)
        self.assertIn("JWT_SECRET_KEY", message)
        self.assertIn("ENCRYPTION_KEY", message)
        self.assertIn("ALLOWED_ORIGINS", message)

    def test_production_accepts_explicit_strong_configuration(self):
        configured = load_settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+asyncpg://app:password@db:5432/seedance",
            JWT_SECRET_KEY="a" * 48,
            ENCRYPTION_KEY="MTIzNDU2Nzg5MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTI=",
            ALLOWED_ORIGINS="https://video.example.com",
            START_EMBEDDED_WORKER=False,
            METRICS_BEARER_TOKEN="m" * 32,
        )
        self.assertTrue(configured.cookie_secure)
        self.assertEqual(["https://video.example.com"], configured.allowed_origins)
        response = Response()
        set_auth_cookies(response, configured, "access", "refresh")
        cookies = response.headers.getlist("set-cookie")
        self.assertTrue(all("Secure" in cookie and "HttpOnly" in cookie for cookie in cookies))


class AppFactoryHealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_health_checks_use_injected_dependencies(self):
        with tempfile.TemporaryDirectory() as output_dir:
            database = FakeDependency()
            redis = FakeDependency()
            configured = load_settings(
                APP_ENV="test",
                OUTPUT_DIR=output_dir,
                START_EMBEDDED_WORKER=False,
            )
            app = create_app(
                configured,
                database_manager=database,
                redis_manager=redis,
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                live = await client.get("/health/live")
                ready = await client.get("/health/ready")
        self.assertEqual(200, live.status_code)
        self.assertEqual({"status": "ok"}, live.json())
        self.assertEqual(200, ready.status_code)
        self.assertEqual("ready", ready.json()["status"])

    async def test_readiness_reports_dependency_failure_without_secret_details(self):
        with tempfile.TemporaryDirectory() as output_dir:
            configured = load_settings(
                APP_ENV="test", OUTPUT_DIR=output_dir, START_EMBEDDED_WORKER=False
            )
            app = create_app(
                configured,
                database_manager=FakeDependency(healthy=False),
                redis_manager=FakeDependency(),
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                ready = await client.get("/health/ready")
        self.assertEqual(503, ready.status_code)
        self.assertEqual("ConnectionError", ready.json()["checks"]["database"]["error_type"])
        self.assertNotIn("unavailable", ready.text)
