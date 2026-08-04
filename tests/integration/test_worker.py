from __future__ import annotations

import asyncio
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from sqlalchemy import delete, func, select

from app.config import load_settings
from app.core.encryption import CredentialCipher
from app.db import DatabaseManager
from app.db.models import MediaLibraryItem, Task, User, UserApiCredential
from app.providers.base import ProviderError, ProviderStatus, ProviderTask
from app.providers.fake import FakeProvider
from app.worker import WorkerService, claim_due_tasks, process_task, retry_delay


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


class CompletedProvider(FakeProvider):
    queries = 0
    downloads = 0

    async def query_task(self, upstream_task_id: str):
        type(self).queries += 1
        return ProviderTask(upstream_task_id=upstream_task_id, status=ProviderStatus.SUCCEEDED, result_url="https://cdn.invalid/video")

    async def download_result(self, _url: str):
        type(self).downloads += 1
        return b"video"


class FailingProvider(FakeProvider):
    async def query_task(self, _upstream_task_id: str):
        raise ProviderError("secret-value-must-not-be-stored", code="provider_query_failed")


@unittest.skipUnless(DATABASE_URL, "TEST_DATABASE_URL is required")
class WorkerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = load_settings(APP_ENV="test", DATABASE_URL=DATABASE_URL, START_EMBEDDED_WORKER=False)
        self.manager = DatabaseManager(self.settings)
        self.user_id = uuid.uuid4()
        cipher, version = CredentialCipher.from_settings(self.settings).encrypt("worker-key")
        async with self.manager.session_factory() as session:
            session.add(User(id=self.user_id, username=f"worker-{self.user_id}", username_normalized=str(self.user_id), email=f"{self.user_id}@example.com", email_normalized=f"{self.user_id}@example.com", password_hash="hash"))
            await session.flush()
            self.credential = UserApiCredential(user_id=self.user_id, name="worker", provider_type="microflow", base_url="https://api.example.com", encrypted_api_key=cipher, encryption_key_version=version)
            session.add(self.credential)
            await session.flush()
            self.task = Task(user_id=self.user_id, model="fake", upstream_model="fake", credential_id=self.credential.id, provider_type="microflow", upstream_task_id="upstream", status="running", prompt="worker")
            session.add(self.task)
            await session.commit()
            self.task_id = self.task.id

    async def asyncTearDown(self):
        async with self.manager.session_factory() as session:
            await session.execute(delete(User).where(User.id == self.user_id))
            await session.commit()
        await self.manager.dispose()

    async def test_two_sessions_claim_once_and_expired_lease_is_reclaimable(self):
        async with self.manager.session_factory() as first, self.manager.session_factory() as second:
            claims = await asyncio.gather(
                claim_due_tasks(first, "worker-a", limit=1),
                claim_due_tasks(second, "worker-b", limit=1),
            )
            self.assertEqual(1, sum(len(items) for items in claims))
            await first.rollback()
            await second.rollback()
        async with self.manager.session_factory() as session:
            task = await session.get(Task, self.task_id)
            task.lease_owner = "dead-worker"
            task.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await session.commit()
        async with self.manager.session_factory() as session:
            reclaimed = await claim_due_tasks(session, "recovery", limit=1)
            await session.commit()
        self.assertEqual([self.task_id], reclaimed)

    async def test_finalization_is_idempotent_and_credential_may_be_disabled(self):
        CompletedProvider.queries = CompletedProvider.downloads = 0
        async with self.manager.session_factory() as session:
            task = await session.get(Task, self.task_id)
            task.lease_owner = "worker"
            task.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=90)
            credential = await session.get(UserApiCredential, self.credential.id)
            credential.is_enabled = False
            await session.commit()
        with (
            patch("app.worker.save_local_object", new=AsyncMock()) as save,
            patch("app.worker.extract_video_thumbnail", new=AsyncMock(return_value=b"thumbnail")),
        ):
            await process_task(self.manager, self.settings, self.task_id, "worker", provider_overrides={"microflow": CompletedProvider})
            async with self.manager.session_factory() as session:
                task = await session.get(Task, self.task_id)
                task.lease_owner = "worker"
                task.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=90)
                await session.commit()
            await process_task(self.manager, self.settings, self.task_id, "worker", provider_overrides={"microflow": CompletedProvider})
        async with self.manager.session_factory() as session:
            count = await session.scalar(select(func.count()).select_from(MediaLibraryItem).where(MediaLibraryItem.task_id == self.task_id))
        self.assertEqual(1, count)
        self.assertEqual(2, save.await_count)

    async def test_retry_is_bounded_redacted_and_eventually_terminal(self):
        self.settings.WORKER_MAX_ATTEMPTS = 2
        for expected_attempt, expected_status in ((1, "running"), (2, "failed")):
            async with self.manager.session_factory() as session:
                task = await session.get(Task, self.task_id)
                task.lease_owner = "worker"
                task.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=90)
                await session.commit()
            with patch("app.worker.retry_delay", return_value=10):
                await process_task(
                    self.manager,
                    self.settings,
                    self.task_id,
                    "worker",
                    provider_overrides={"microflow": FailingProvider},
                )
            async with self.manager.session_factory() as session:
                task = await session.get(Task, self.task_id)
                self.assertEqual(expected_attempt, task.attempt_count)
                self.assertEqual(expected_status, task.status)
                self.assertEqual("ProviderError", task.last_provider_error)
                self.assertNotIn("secret-value", task.error_message or "")
        self.assertIsNone(task.next_poll_at)

    async def test_graceful_stop_does_not_claim_new_work(self):
        service = WorkerService(self.settings)
        service.request_stop()
        with patch.object(service, "run_once", new=AsyncMock()) as run_once:
            await service.run()
        run_once.assert_not_awaited()

    def test_retry_delay_has_exponential_cap_and_jitter_bound(self):
        with patch("app.worker.random.uniform", return_value=0.75):
            self.assertEqual(2.75, retry_delay(1))
            self.assertEqual(256.75, retry_delay(100))
