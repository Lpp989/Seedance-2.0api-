from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path

import httpx
from sqlalchemy import select

from app.config import load_settings
from app.db import DatabaseManager
from app.db.base import Base
from app.db.models import Task
from app.factory import create_app
from app.providers.base import ProviderError, ProviderStatus, ProviderTask
from app.providers.fake import FakeProvider
from tests.test_auth import InMemoryRedisManager


async def public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


class RecordingProvider(FakeProvider):
    creates = 0
    cancels = 0

    async def create_task(self, request):
        type(self).creates += 1
        task = await super().create_task(request)
        task.request_redacted = {"model": request.model, "authorization": "[REDACTED]"}
        return task

    async def query_task(self, upstream_task_id: str):
        return ProviderTask(upstream_task_id=upstream_task_id, status=ProviderStatus.RUNNING)

    async def cancel_task(self, upstream_task_id: str):
        type(self).cancels += 1


class UnknownSubmissionProvider(RecordingProvider):
    async def create_task(self, request):
        raise ProviderError("unknown", code="submission_unknown", submission_unknown=True)


class TaskLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        RecordingProvider.creates = 0
        RecordingProvider.cancels = 0
        self.tempdir = tempfile.TemporaryDirectory()
        path = (Path(self.tempdir.name) / "tasks.db").as_posix()
        settings = load_settings(APP_ENV="test", DATABASE_URL=f"sqlite+aiosqlite:///{path}", OUTPUT_DIR=str(Path(self.tempdir.name) / "out"), START_EMBEDDED_WORKER=False)
        self.database = DatabaseManager(settings)
        async with self.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.app = create_app(settings, database_manager=self.database, redis_manager=InMemoryRedisManager())
        self.app.state.provider_resolver = public_resolver
        self.app.state.provider_overrides = {"microflow": RecordingProvider}
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        await self.client.post("/api/auth/register", json={"username": "alice", "email": "alice@example.com", "password": "Secure123"})
        credential = await self.client.post("/api/settings/api-credentials", json={"name": "primary", "provider_type": "microflow", "base_url": "https://api.example.com", "api_key": "private-key"})
        self.credential_id = credential.json()["id"]
        model = await self.client.post(f"/api/settings/api-credentials/{self.credential_id}/models", json={"display_name": "Fake", "upstream_model": "fake-model"})
        self.model_id = model.json()["id"]

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.database.dispose()
        self.tempdir.cleanup()

    def payload(self, key="submission-1", prompt="hello"):
        return {"credential_id": self.credential_id, "model_id": self.model_id, "submission_key": key, "confirmed": True, "prompt": prompt, "duration": 5, "ratio": "16:9", "resolution": "720p"}

    async def test_confirmation_idempotency_redaction_status_and_cancel(self):
        unconfirmed = await self.client.post("/api/create_task", json={**self.payload(), "confirmed": False})
        self.assertEqual(409, unconfirmed.status_code)
        first = await self.client.post("/api/create_task", json=self.payload())
        duplicate = await self.client.post("/api/create_task", json=self.payload())
        self.assertEqual(201, first.status_code, first.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(1, RecordingProvider.creates)
        task_id = first.json()["task"]["id"]
        conflict = await self.client.post("/api/create_task", json=self.payload(prompt="different"))
        self.assertEqual(409, conflict.status_code)
        status = await self.client.get(f"/api/check_status/{task_id}")
        self.assertEqual("running", status.json()["status"])
        canceled = await self.client.delete(f"/api/tasks/{task_id}")
        self.assertEqual("canceled", canceled.json()["task"]["status"])
        self.assertEqual(1, RecordingProvider.cancels)
        async with self.database.session_factory() as session:
            task = await session.scalar(select(Task).where(Task.id == uuid.UUID(task_id)))
            self.assertEqual(self.credential_id, str(task.credential_id))
            self.assertNotIn("private-key", str(task.request_payload_redacted))

    async def test_submission_unknown_is_persisted_without_retry(self):
        self.app.state.provider_overrides = {"microflow": UnknownSubmissionProvider}
        response = await self.client.post("/api/create_task", json=self.payload("unknown"))
        self.assertEqual(201, response.status_code)
        self.assertEqual("submission_unknown", response.json()["task"]["status"])

    async def test_cross_user_task_matrix_returns_404(self):
        created = await self.client.post("/api/create_task", json=self.payload("private"))
        task_id = created.json()["task"]["id"]
        other = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        try:
            await other.post("/api/auth/register", json={"username": "bob", "email": "bob@example.com", "password": "Secure123"})
            self.assertEqual([], (await other.get("/api/tasks")).json()["tasks"])
            self.assertEqual(404, (await other.get(f"/api/check_status/{task_id}")).status_code)
            self.assertEqual(404, (await other.delete(f"/api/tasks/{task_id}")).status_code)
            self.assertEqual(404, (await other.get(f"/api/video/{task_id}")).status_code)
        finally:
            await other.aclose()
