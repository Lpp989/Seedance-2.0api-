from __future__ import annotations

import json
import logging
import tempfile
import unittest
import uuid
from pathlib import Path

import httpx
from sqlalchemy import select

from app.config import load_settings
from app.db import DatabaseManager
from app.db.base import Base
from app.db.models import SecurityAuditEvent, User, UserSession
from app.factory import create_app
from app.observability import JSONLogFormatter, SensitiveDataFilter, sanitize_payload
from tests.test_auth import InMemoryRedisManager, PNG_BYTES


class CaptureAlertSink:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def report(self, payload: dict) -> None:
        self.payloads.append(payload)


class AdminSecurityObservabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.settings = load_settings(
            APP_ENV="test",
            DATABASE_URL=f"sqlite+aiosqlite:///{(root / 'admin.db').as_posix()}",
            SQLITE_DB_PATH=str(root / "legacy.db"),
            OUTPUT_DIR=str(root / "outputs"),
            JWT_SECRET_KEY="test-secret-that-is-long-enough-for-hmac-123456",
            START_EMBEDDED_WORKER=False,
            METRICS_BEARER_TOKEN="test-metrics-token-that-is-long-enough",
        )
        self.database = DatabaseManager(self.settings)
        async with self.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.alerts = CaptureAlertSink()
        self.app = create_app(
            self.settings,
            database_manager=self.database,
            redis_manager=InMemoryRedisManager(),
            alert_sink=self.alerts,
        )

        @self.app.get("/test-unhandled-error")
        async def unhandled_error() -> None:
            raise RuntimeError("password=must-not-leak")

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False),
            base_url="http://testserver",
        )
        registered = await self.client.post(
            "/api/auth/register",
            json={"username": "admin", "email": "admin@example.com", "password": "Secure123"},
        )
        self.assertEqual(201, registered.status_code, registered.text)
        async with self.database.session_factory() as session:
            admin = await session.scalar(select(User).where(User.username_normalized == "admin"))
            assert admin is not None
            admin.is_admin = True
            self.admin_id = admin.id
            await session.commit()
        self.bob = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False),
            base_url="http://testserver",
        )
        bob = await self.bob.post(
            "/api/auth/register",
            json={"username": "bob", "email": "bob@example.com", "password": "Secure123"},
        )
        self.assertEqual(201, bob.status_code, bob.text)
        self.bob_id = uuid.UUID(bob.json()["user"]["id"])

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.bob.aclose()
        await self.database.dispose()
        self.tempdir.cleanup()

    async def test_admin_listing_stats_actions_and_audit(self) -> None:
        denied = await self.bob.get("/api/admin/users")
        self.assertEqual(403, denied.status_code)

        listing = await self.client.get("/api/admin/users", params={"q": "BOB"})
        self.assertEqual(200, listing.status_code, listing.text)
        self.assertEqual(["bob"], [item["username"] for item in listing.json()["users"]])
        stats = await self.client.get("/api/admin/stats")
        self.assertEqual(2, stats.json()["users"]["total"])

        unconfirmed = await self.client.post(
            f"/api/admin/users/{self.bob_id}/action",
            json={"action": "disable", "confirmed": False},
        )
        self.assertEqual(409, unconfirmed.status_code)
        self.assertEqual(
            409,
            (
                await self.client.post(
                    f"/api/admin/users/{self.admin_id}/action",
                    json={"action": "delete", "confirmed": True},
                )
            ).status_code,
        )

        deleted = await self.client.post(
            f"/api/admin/users/{self.bob_id}/action",
            json={"action": "delete", "confirmed": True},
        )
        self.assertEqual(200, deleted.status_code, deleted.text)
        self.assertEqual(401, (await self.bob.get("/api/auth/me")).status_code)
        restored = await self.client.post(
            f"/api/admin/users/{self.bob_id}/action",
            json={"action": "restore", "confirmed": True},
        )
        self.assertEqual(200, restored.status_code, restored.text)

        async with self.database.session_factory() as session:
            events = list(
                await session.scalars(
                    select(SecurityAuditEvent).where(SecurityAuditEvent.event_type.like("admin_user_%"))
                )
            )
            bob_sessions = list(await session.scalars(select(UserSession).where(UserSession.user_id == self.bob_id)))
        self.assertEqual(2, len(events))
        self.assertTrue(all(event.details["actor_id"] == str(self.admin_id) for event in events))
        self.assertTrue(all(item.revoked_at is not None for item in bob_sessions))
        self.assertNotIn("Secure123", str([event.details for event in events]))

    async def test_security_headers_request_limit_metrics_alerts_and_rate_scopes(self) -> None:
        login_page = await self.client.get("/login", headers={"X-Request-ID": "qa-request-1"})
        self.assertEqual("qa-request-1", login_page.headers["x-request-id"])
        for header in (
            "content-security-policy",
            "x-content-type-options",
            "referrer-policy",
            "x-frame-options",
            "permissions-policy",
        ):
            self.assertIn(header, login_page.headers)
        self.assertEqual("no-store", login_page.headers["cache-control"])
        self.settings.APP_ENV = "production"
        production_headers = await self.client.get("/legal/privacy")
        self.assertIn("max-age=31536000", production_headers.headers["strict-transport-security"])
        self.settings.APP_ENV = "test"
        for document in ("terms", "privacy", "content", "data-deletion"):
            legal = await self.client.get(f"/legal/{document}")
            self.assertEqual(200, legal.status_code, legal.text)
        self.assertEqual(404, (await self.client.get("/legal/not-a-document")).status_code)
        guide = await self.client.get("/help")
        self.assertEqual(200, guide.status_code, guide.text)
        self.assertIn("如何配置视频生成 API", guide.text)
        self.assertIn("不会创建视频任务", guide.text)
        faq = await self.client.get("/faq")
        self.assertEqual(200, faq.status_code, faq.text)
        self.assertIn("由谁收费", faq.text)
        self.assertIn("submission_unknown", faq.text)
        self.assertIn('href="/help"', login_page.text)
        self.assertIn('href="/faq"', login_page.text)

        self.settings.REGISTRATION_ENABLED = False
        registration = await self.client.post(
            "/api/auth/register",
            json={"username": "closed-user", "email": "closed@example.com", "password": "Secure123"},
        )
        self.assertEqual(403, registration.status_code)
        self.assertEqual("registration_disabled", registration.json()["error"]["code"])
        self.settings.REGISTRATION_ENABLED = True

        self.settings.WRITE_FREEZE_ENABLED = True
        frozen = await self.client.post(
            "/api/auth/login", json={"identifier": "admin", "password": "Secure123"}
        )
        self.assertEqual(503, frozen.status_code)
        self.assertEqual("write_freeze_enabled", frozen.json()["error"]["code"])
        self.assertEqual(200, (await self.client.get("/health/live")).status_code)
        self.settings.WRITE_FREEZE_ENABLED = False

        too_large = await self.client.post(
            "/api/auth/login",
            headers={"Content-Length": str(211 * 1024 * 1024)},
            content=b"{}",
        )
        self.assertEqual(413, too_large.status_code, too_large.text)

        self.assertEqual(401, (await self.client.get("/metrics")).status_code)
        metrics = await self.client.get(
            "/metrics", headers={"Authorization": f"Bearer {self.settings.METRICS_BEARER_TOKEN}"}
        )
        self.assertEqual(200, metrics.status_code, metrics.text)
        for metric in (
            "seedance_http_requests_total",
            "seedance_task_queue",
            "seedance_dependency_up",
            "seedance_storage_total_bytes",
            "seedance_storage_free_bytes",
            "seedance_storage_free_ratio",
        ):
            self.assertIn(metric, metrics.text)

        self.settings.RATE_LIMIT_UPLOAD_PER_MINUTE = 1
        first_upload = await self.client.post(
            "/api/upload", files={"file": ("one.png", PNG_BYTES, "image/png")}
        )
        self.assertEqual(200, first_upload.status_code, first_upload.text)
        second_upload = await self.client.post(
            "/api/upload", files={"file": ("two.png", PNG_BYTES, "image/png")}
        )
        self.assertEqual(429, second_upload.status_code, second_upload.text)

        self.settings.RATE_LIMIT_CREATE_TASK_PER_MINUTE = 1
        invalid_task = {
            "credential_id": str(uuid.uuid4()), "model_id": str(uuid.uuid4()),
            "submission_key": "p9-one", "confirmed": True, "prompt": "offline",
        }
        self.assertEqual(404, (await self.client.post("/api/create_task", json=invalid_task)).status_code)
        invalid_task["submission_key"] = "p9-two"
        self.assertEqual(429, (await self.client.post("/api/create_task", json=invalid_task)).status_code)

        self.settings.RATE_LIMIT_CREDENTIAL_TEST_PER_MINUTE = 1
        missing = uuid.uuid4()
        self.assertEqual(404, (await self.client.post(f"/api/settings/api-credentials/{missing}/test")).status_code)
        self.assertEqual(429, (await self.client.post(f"/api/settings/api-credentials/{missing}/test")).status_code)

        failed = await self.client.get("/test-unhandled-error")
        self.assertEqual(500, failed.status_code)
        self.assertEqual(1, len(self.alerts.payloads))
        serialized = json.dumps(self.alerts.payloads)
        self.assertNotIn("must-not-leak", serialized)
        self.assertNotIn("cookie", serialized.casefold())

    def test_json_log_redaction(self) -> None:
        record = logging.LogRecord(
            "seedance.test", logging.ERROR, __file__, 1,
            "Authorization: Bearer abc.def password=Secret123", (), None,
        )
        self.assertTrue(SensitiveDataFilter().filter(record))
        payload = json.loads(JSONLogFormatter().format(record))
        self.assertNotIn("abc.def", payload["message"])
        self.assertNotIn("Secret123", payload["message"])
        alert = sanitize_payload(
            {"event": "provider_failure", "prompt": "private story", "media_url": "https://example.test/private"}
        )
        self.assertEqual("[REDACTED]", alert["prompt"])
        self.assertEqual("[REDACTED]", alert["media_url"])
