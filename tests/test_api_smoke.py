from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app import database
from app.config import settings
from main import app


EXPECTED_API_OPERATIONS = {
    ("GET", "/api/admin/stats"),
    ("GET", "/api/admin/users"),
    ("POST", "/api/admin/users/{user_id}/action"),
    ("GET", "/api/admin/audit-events"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/refresh"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/logout-all"),
    ("GET", "/api/auth/me"),
    ("GET", "/api/providers"),
    ("GET", "/api/settings/api-credentials"),
    ("POST", "/api/settings/api-credentials"),
    ("PUT", "/api/settings/api-credentials/{credential_id}"),
    ("DELETE", "/api/settings/api-credentials/{credential_id}"),
    ("POST", "/api/settings/api-credentials/{credential_id}/test"),
    ("GET", "/api/settings/api-credentials/{credential_id}/models"),
    ("POST", "/api/settings/api-credentials/{credential_id}/models"),
    ("PUT", "/api/settings/api-models/{model_id}"),
    ("DELETE", "/api/settings/api-models/{model_id}"),
    ("POST", "/api/provider-mappings/validate"),
    ("POST", "/api/provider-mappings/test"),
    ("POST", "/api/provider-mappings/import"),
    ("PUT", "/api/provider-mappings/{mapping_id}"),
    ("POST", "/api/provider-mappings/{mapping_id}/verify"),
    ("GET", "/api/diagnostics"),
    ("POST", "/api/conversations"),
    ("GET", "/api/conversations"),
    ("GET", "/api/conversations/{conversation_id}/messages"),
    ("POST", "/api/messages"),
    ("PATCH", "/api/conversations/{conversation_id}"),
    ("DELETE", "/api/conversations/{conversation_id}"),
    ("POST", "/api/create_task"),
    ("GET", "/api/task-options"),
    ("GET", "/api/check_status/{task_id}"),
    ("GET", "/api/tasks"),
    ("DELETE", "/api/tasks/{task_id}"),
    ("GET", "/api/video/{task_id}"),
    ("GET", "/api/media/library"),
    ("GET", "/api/media/library/mentions"),
    ("GET", "/api/media/library/stats"),
    ("DELETE", "/api/media/{item_id}"),
    ("GET", "/api/media/{item_id}/content"),
    ("POST", "/api/upload"),
}


class APIBaselineSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tempdir.name, "smoke.db")
        self.patches = [
            patch.object(database, "DB_PATH", self.db_path),
            patch.object(settings, "SEEDANCE20_KEY", "[ENCRYPTION_KEY]"),
            patch.object(settings, "IMGBB_API_KEY", ""),
            patch.object(settings, "TEMPFILE_ENABLED", False),
            patch.object(settings, "OSS_KEY_ID", ""),
            patch.object(settings, "OSS_ACCESSKEY", ""),
            patch.object(settings, "OSS_BUCKET_NAME", ""),
        ]
        for active_patch in self.patches:
            active_patch.start()
        await database.init_db()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        for active_patch in reversed(self.patches):
            active_patch.stop()
        self.tempdir.cleanup()

    def test_api_route_inventory_is_frozen(self):
        actual = {
            (method, route.path)
            for route in app.routes
            if route.path.startswith("/api/")
            for method in (route.methods or set())
            if method not in {"HEAD", "OPTIONS"}
        }
        self.assertEqual(EXPECTED_API_OPERATIONS, actual)

    async def test_every_endpoint_has_a_safe_minimum_smoke_request(self):
        response = await self.client.get("/")
        self.assertEqual(200, response.status_code)
        response = await self.client.get("/login")
        self.assertEqual(200, response.status_code)

        public_auth_requests = [
            ("POST", "/api/auth/register", {}, 422),
            ("POST", "/api/auth/login", {}, 422),
            ("POST", "/api/auth/refresh", None, 401),
            ("POST", "/api/auth/logout", None, 204),
            ("POST", "/api/auth/logout-all", None, 401),
            ("GET", "/api/auth/me", None, 401),
        ]
        for method, path, payload, expected_status in public_auth_requests:
            with self.subTest(method=method, path=path):
                response = await self.client.request(method, path, json=payload)
                self.assertEqual(expected_status, response.status_code, response.text)

        protected_requests = [
            ("GET", "/api/providers", None),
            ("GET", "/api/settings/api-credentials", None),
            ("POST", "/api/settings/api-credentials", {}),
            ("PUT", "/api/settings/api-credentials/00000000-0000-4000-8000-000000000000", {}),
            ("DELETE", "/api/settings/api-credentials/00000000-0000-4000-8000-000000000000", None),
            ("POST", "/api/settings/api-credentials/00000000-0000-4000-8000-000000000000/test", None),
            ("GET", "/api/settings/api-credentials/00000000-0000-4000-8000-000000000000/models", None),
            ("POST", "/api/settings/api-credentials/00000000-0000-4000-8000-000000000000/models", {}),
            ("PUT", "/api/settings/api-models/00000000-0000-4000-8000-000000000000", {}),
            ("DELETE", "/api/settings/api-models/00000000-0000-4000-8000-000000000000", None),
            ("POST", "/api/provider-mappings/validate", {}),
            ("POST", "/api/provider-mappings/test", {}),
            ("POST", "/api/provider-mappings/import", {}),
            ("PUT", "/api/provider-mappings/00000000-0000-4000-8000-000000000000", {}),
            ("POST", "/api/provider-mappings/00000000-0000-4000-8000-000000000000/verify", {}),
            ("GET", "/api/diagnostics", None),
            ("POST", "/api/conversations", {"title": "smoke"}),
            ("GET", "/api/conversations", None),
            ("GET", "/api/conversations/missing/messages", None),
            ("POST", "/api/messages", {"conversation_id": "missing", "role": "user", "text": "x"}),
            ("PATCH", "/api/conversations/missing", {"title": "x"}),
            ("DELETE", "/api/conversations/missing", None),
            ("POST", "/api/create_task", {"model": "unknown"}),
            ("GET", "/api/task-options", None),
            ("GET", "/api/check_status/missing", None),
            ("GET", "/api/tasks", None),
            ("DELETE", "/api/tasks/missing", None),
            ("GET", "/api/video/missing", None),
            ("GET", "/api/media/library", None),
            ("GET", "/api/media/library/mentions", None),
            ("GET", "/api/media/library/stats", None),
            ("DELETE", "/api/media/missing", None),
            ("POST", "/api/upload", None),
        ]
        for method, path, payload in protected_requests:
            with self.subTest(method=method, path=path):
                response = await self.client.request(method, path, json=payload)
                self.assertEqual(401, response.status_code, response.text)
