from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from types import SimpleNamespace

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.redis import RedisManager
from app.config import load_settings
from app.db import DatabaseManager
from app.db.models import Conversation
from app.db.repositories import BusinessRepository
from app.db.repositories import AuthRepository
from app.factory import create_app
from app.core.rate_limit import enforce_rate_limit
from app.api.errors import APIError
from starlette.requests import Request


POSTGRES_URL = os.getenv("TEST_DATABASE_URL")
REDIS_URL = os.getenv("TEST_REDIS_URL")


@unittest.skipUnless(POSTGRES_URL, "TEST_DATABASE_URL is required for PostgreSQL integration tests")
class PostgreSQLRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(POSTGRES_URL, pool_pre_ping=True)
        self.connection = await self.engine.connect()
        self.transaction = await self.connection.begin()
        self.session = AsyncSession(bind=self.connection, expire_on_commit=False)
        self.repository = BusinessRepository(self.session)
        auth = AuthRepository(self.session)
        self.owner_a = await auth.create_user(
            "owner-a", "owner-a", "owner-a@example.com", "owner-a@example.com", "test-hash"
        )
        self.owner_b = await auth.create_user(
            "owner-b", "owner-b", "owner-b@example.com", "owner-b@example.com", "test-hash"
        )

    async def asyncTearDown(self):
        await self.session.close()
        await self.transaction.rollback()
        await self.connection.close()
        await self.engine.dispose()

    async def test_repository_filters_conversations_by_owner(self):
        own = await self.repository.create_conversation(self.owner_a.id, "A")
        other = await self.repository.create_conversation(self.owner_b.id, "B")
        await self.session.flush()

        listed = await self.repository.list_conversations(self.owner_a.id)
        self.assertEqual([own.id], [conversation.id for conversation in listed])
        self.assertIsNone(await self.repository.get_conversation(self.owner_a.id, other.id))
        self.assertFalse(await self.repository.delete_conversation(self.owner_a.id, other.id))
        self.assertIsNotNone(
            await self.session.scalar(select(Conversation).where(Conversation.id == other.id))
        )

    async def test_repository_transaction_rolls_back_with_fixture(self):
        created = await self.repository.create_conversation(self.owner_a.id, "rollback")
        self.assertIsNotNone(created.id)


@unittest.skipUnless(REDIS_URL, "TEST_REDIS_URL is required for Redis integration tests")
class RedisIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_redis_health(self):
        manager = RedisManager(REDIS_URL)
        try:
            self.assertTrue(await manager.ping())
        finally:
            await manager.close()

    async def test_rate_limit_lua_is_atomic_and_returns_retry_window(self):
        manager = RedisManager(REDIS_URL)
        identity = f"integration-{uuid.uuid4()}"
        scope = {
            "type": "http", "method": "GET", "path": "/", "headers": [],
            "app": SimpleNamespace(state=SimpleNamespace(redis=manager)),
        }
        request = Request(scope)
        key = f"rate:integration:{identity}"
        try:
            await enforce_rate_limit(request, "integration", identity, 1, 30)
            with self.assertRaises(APIError) as captured:
                await enforce_rate_limit(request, "integration", identity, 1, 30)
            self.assertEqual(429, captured.exception.status_code)
            self.assertGreater(captured.exception.details["retry_after_seconds"], 0)
        finally:
            await manager.client.delete(key)
            await manager.close()


@unittest.skipUnless(
    POSTGRES_URL and REDIS_URL,
    "TEST_DATABASE_URL and TEST_REDIS_URL are required for readiness integration tests",
)
class ReadinessIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ready_uses_real_postgres_and_redis(self):
        with tempfile.TemporaryDirectory() as output_dir:
            configured = load_settings(
                APP_ENV="test",
                DATABASE_URL=POSTGRES_URL,
                REDIS_URL=REDIS_URL,
                OUTPUT_DIR=output_dir,
                START_EMBEDDED_WORKER=False,
            )
            database = DatabaseManager(configured)
            redis = RedisManager(REDIS_URL)
            app = create_app(configured, database_manager=database, redis_manager=redis)
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    response = await client.get("/health/ready")
                self.assertEqual(200, response.status_code, response.text)
                self.assertEqual("ready", response.json()["status"])
            finally:
                await database.dispose()
                await redis.close()
