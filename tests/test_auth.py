from __future__ import annotations

import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image
from sqlalchemy import select

from app.config import load_settings
from app.db import DatabaseManager
from app.db.base import Base
from app.db.models import MediaLibraryItem, SecurityAuditEvent, Task, User
from app.factory import create_app
from app.media_cleanup import run_media_cleanup_once
from app import oss_client


def make_png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return output.getvalue()


PNG_BYTES = make_png()


class InMemoryRedisClient:
    def __init__(self):
        self.values: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]

    async def expire(self, key: str, _seconds: int) -> bool:
        return key in self.values

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class InMemoryRedisManager:
    def __init__(self):
        self.client = InMemoryRedisClient()

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class AuthenticationAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        db_path = (Path(self.tempdir.name) / "auth.db").as_posix()
        self.settings = load_settings(
            APP_ENV="test",
            DATABASE_URL=f"sqlite+aiosqlite:///{db_path}",
            SQLITE_DB_PATH=str(Path(self.tempdir.name) / "legacy.db"),
            OUTPUT_DIR=str(Path(self.tempdir.name) / "outputs"),
            JWT_SECRET_KEY="test-secret-that-is-long-enough-for-hmac-123456",
            START_EMBEDDED_WORKER=False,
        )
        self.database = DatabaseManager(self.settings)
        self.storage_patch = patch.object(oss_client, "settings", self.settings)
        self.storage_patch.start()
        async with self.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.redis = InMemoryRedisManager()
        self.app = create_app(
            self.settings, database_manager=self.database, redis_manager=self.redis
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.database.dispose()
        self.storage_patch.stop()
        self.tempdir.cleanup()

    async def register(self, username: str = "alice", email: str = "alice@example.com"):
        return await self.client.post(
            "/api/auth/register",
            json={"username": username, "email": email, "password": "Secure123"},
        )

    async def test_register_me_logout_and_login_without_user_enumeration(self):
        registered = await self.register()
        self.assertEqual(201, registered.status_code, registered.text)
        cookies = registered.headers.get_list("set-cookie")
        self.assertEqual(2, len(cookies))
        self.assertTrue(all("HttpOnly" in cookie and "SameSite=lax" in cookie for cookie in cookies))
        self.assertTrue(all("Secure" not in cookie for cookie in cookies))
        self.assertNotIn("access_token", registered.text)

        me = await self.client.get("/api/auth/me")
        self.assertEqual(200, me.status_code, me.text)
        self.assertEqual("alice", me.json()["username"])

        logged_out = await self.client.post("/api/auth/logout")
        self.assertEqual(204, logged_out.status_code)
        self.assertEqual(401, (await self.client.get("/api/auth/me")).status_code)

        nonexistent = await self.client.post(
            "/api/auth/login", json={"identifier": "nobody", "password": "wrong"}
        )
        wrong = await self.client.post(
            "/api/auth/login", json={"identifier": "alice", "password": "wrong"}
        )
        self.assertEqual(401, nonexistent.status_code)
        self.assertEqual(nonexistent.json()["error"]["code"], wrong.json()["error"]["code"])

        logged_in = await self.client.post(
            "/api/auth/login",
            json={"identifier": "ALICE@EXAMPLE.COM", "password": "Secure123"},
        )
        self.assertEqual(200, logged_in.status_code, logged_in.text)

    async def test_password_policy_and_registration_conflict(self):
        weak = await self.client.post(
            "/api/auth/register",
            json={"username": "alice", "email": "alice@example.com", "password": "password"},
        )
        self.assertEqual(422, weak.status_code)
        self.assertEqual("password_policy_failed", weak.json()["error"]["code"])
        self.assertEqual(201, (await self.register()).status_code)
        duplicate = await self.register(username="ALICE", email="other@example.com")
        self.assertEqual(409, duplicate.status_code)
        self.assertEqual("registration_conflict", duplicate.json()["error"]["code"])

    async def test_refresh_rotation_and_replay_revoke_the_family(self):
        self.assertEqual(201, (await self.register()).status_code)
        old_refresh = self.client.cookies.get("refresh_token")
        refreshed = await self.client.post("/api/auth/refresh")
        self.assertEqual(200, refreshed.status_code, refreshed.text)
        new_refresh = self.client.cookies.get("refresh_token")
        self.assertNotEqual(old_refresh, new_refresh)

        replay_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )
        try:
            replay_client.cookies.set("refresh_token", old_refresh)
            replay = await replay_client.post("/api/auth/refresh")
        finally:
            await replay_client.aclose()
        self.assertEqual(401, replay.status_code, replay.text)
        self.assertEqual("refresh_token_replayed", replay.json()["error"]["code"])

        self.client.cookies.set("refresh_token", new_refresh)
        rejected = await self.client.post("/api/auth/refresh")
        self.assertEqual(401, rejected.status_code)

    async def test_logout_all_revokes_other_session(self):
        self.assertEqual(201, (await self.register()).status_code)
        second = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )
        try:
            logged_in = await second.post(
                "/api/auth/login",
                json={"identifier": "alice", "password": "Secure123"},
            )
            self.assertEqual(200, logged_in.status_code)
            second_refresh = second.cookies.get("refresh_token")
            self.assertEqual(204, (await self.client.post("/api/auth/logout-all")).status_code)
            second.cookies.clear()
            second.cookies.set("refresh_token", second_refresh)
            self.assertEqual(401, (await second.post("/api/auth/refresh")).status_code)
        finally:
            await second.aclose()

    async def test_disabled_account_is_rejected(self):
        self.assertEqual(201, (await self.register()).status_code)
        async with self.database.session_factory() as session:
            user = await session.scalar(select(User).where(User.username_normalized == "alice"))
            user.is_active = False
            await session.commit()
        self.client.cookies.clear()
        response = await self.client.post(
            "/api/auth/login", json={"identifier": "alice", "password": "Secure123"}
        )
        self.assertEqual(403, response.status_code)
        self.assertEqual("account_disabled", response.json()["error"]["code"])

    async def test_expired_access_token_and_closed_registration(self):
        self.settings.ACCESS_TOKEN_TTL_SECONDS = -1
        registered = await self.register()
        self.assertEqual(201, registered.status_code)
        self.assertEqual(401, (await self.client.get("/api/auth/me")).status_code)

        self.client.cookies.clear()
        self.settings.REGISTRATION_ENABLED = False
        closed = await self.register(username="bob", email="bob@example.com")
        self.assertEqual(403, closed.status_code)
        self.assertEqual("registration_disabled", closed.json()["error"]["code"])

    async def test_origin_check_and_rate_limit(self):
        blocked = await self.client.post(
            "/api/auth/register",
            headers={"Origin": "https://evil.example"},
            json={"username": "alice", "email": "alice@example.com", "password": "Secure123"},
        )
        self.assertEqual(403, blocked.status_code)
        for index in range(5):
            response = await self.client.post(
                "/api/auth/register",
                json={
                    "username": f"user{index}",
                    "email": f"user{index}@example.com",
                    "password": "Secure123",
                },
            )
            self.assertEqual(201, response.status_code, response.text)
            self.client.cookies.clear()
        limited = await self.client.post(
            "/api/auth/register",
            json={"username": "user6", "email": "user6@example.com", "password": "Secure123"},
        )
        self.assertEqual(429, limited.status_code)

    async def test_audit_events_do_not_store_passwords_or_cookies(self):
        self.assertEqual(201, (await self.register()).status_code)
        async with self.database.session_factory() as session:
            events = list(await session.scalars(select(SecurityAuditEvent)))
        self.assertTrue(events)
        serialized = " ".join(str(event.details) for event in events)
        self.assertNotIn("Secure123", serialized)
        self.assertNotIn("access_token", serialized)

    async def test_cross_user_conversation_matrix_returns_404(self):
        self.assertEqual(201, (await self.register()).status_code)
        created = await self.client.post("/api/conversations", json={"title": "private"})
        self.assertEqual(200, created.status_code, created.text)
        conversation_id = created.json()["conversation"]["id"]

        other = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )
        try:
            registered = await other.post(
                "/api/auth/register",
                json={"username": "bob", "email": "bob@example.com", "password": "Secure123"},
            )
            self.assertEqual(201, registered.status_code, registered.text)
            self.assertEqual([], (await other.get("/api/conversations")).json()["conversations"])
            requests = [
                await other.get(f"/api/conversations/{conversation_id}/messages"),
                await other.patch(f"/api/conversations/{conversation_id}", json={"title": "stolen"}),
                await other.post(
                    "/api/messages",
                    json={"conversation_id": conversation_id, "role": "user", "text": "stolen"},
                ),
                await other.delete(f"/api/conversations/{conversation_id}"),
            ]
            self.assertTrue(all(response.status_code == 404 for response in requests))
        finally:
            await other.aclose()

        own = await self.client.get(f"/api/conversations/{conversation_id}/messages")
        self.assertEqual(200, own.status_code, own.text)

    async def test_client_owner_fields_are_rejected(self):
        self.assertEqual(201, (await self.register()).status_code)
        response = await self.client.post(
            "/api/conversations",
            json={"title": "spoofed", "user_id": "22222222-2222-4222-8222-222222222222"},
        )
        self.assertEqual(422, response.status_code)

    async def test_cross_user_task_and_media_references_return_404(self):
        self.assertEqual(201, (await self.register()).status_code)
        conversation = await self.client.post("/api/conversations", json={"title": "mine"})
        conversation_id = conversation.json()["conversation"]["id"]

        other = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )
        try:
            registered = await other.post(
                "/api/auth/register",
                json={"username": "bob", "email": "bob@example.com", "password": "Secure123"},
            )
            self.assertEqual(201, registered.status_code, registered.text)
            uploaded = await other.post(
                "/api/upload", files={"file": ("private.png", PNG_BYTES, "image/png")}
            )
            media_id = uploaded.json()["media"]["id"]
            async with self.database.session_factory() as session:
                bob = await session.scalar(select(User).where(User.username_normalized == "bob"))
                task = Task(user_id=bob.id, model="fake", prompt="private")
                session.add(task)
                await session.commit()
                task_id = str(task.id)
        finally:
            await other.aclose()

        task_reference = await self.client.post(
            "/api/messages",
            json={
                "conversation_id": conversation_id,
                "role": "user",
                "text": "steal task",
                "task_id": task_id,
            },
        )
        media_reference = await self.client.post(
            "/api/messages",
            json={
                "conversation_id": conversation_id,
                "role": "user",
                "text": "steal media",
                "attachments": [{"id": media_id}],
            },
        )
        self.assertEqual(404, task_reference.status_code)
        self.assertEqual("task_not_found", task_reference.json()["error"]["code"])
        self.assertEqual(404, media_reference.status_code)
        self.assertEqual("media_not_found", media_reference.json()["error"]["code"])

    async def test_cross_user_media_list_download_and_delete_are_isolated(self):
        self.assertEqual(201, (await self.register()).status_code)
        uploaded = await self.client.post(
            "/api/upload", files={"file": ("photo.png", PNG_BYTES, "image/png")}
        )
        self.assertEqual(200, uploaded.status_code, uploaded.text)
        media = uploaded.json()["media"]
        self.assertTrue(media["storage_path"].startswith(f"users/{media['user_id']}/"))
        self.assertEqual(200, (await self.client.get(media["signed_url"])).status_code)

        other = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        try:
            self.assertEqual(201, (await other.post("/api/auth/register", json={"username": "bob", "email": "bob@example.com", "password": "Secure123"})).status_code)
            self.assertEqual([], (await other.get("/api/media/library")).json()["media"])
            self.assertEqual(404, (await other.get(media["signed_url"])).status_code)
            self.assertEqual(404, (await other.delete(f"/api/media/{media['id']}" )).status_code)
        finally:
            await other.aclose()
        self.assertEqual(200, (await self.client.delete(f"/api/media/{media['id']}" )).status_code)
        self.assertEqual(404, (await self.client.get(media["signed_url"])).status_code)
        physical_path = Path(self.settings.OUTPUT_DIR) / media["storage_path"]
        self.assertTrue(physical_path.is_file())
        self.assertEqual(1, await run_media_cleanup_once(self.database, self.settings, "cleanup-test"))
        self.assertFalse(physical_path.exists())
        async with self.database.session_factory() as session:
            self.assertIsNone(await session.get(MediaLibraryItem, uuid.UUID(media["id"])))
            completed = await session.scalar(select(SecurityAuditEvent).where(
                SecurityAuditEvent.event_type == "media_cleanup_completed"
            ))
            self.assertIsNotNone(completed)

    async def test_upload_uses_detected_mime_and_rejects_invalid_or_oversize_data(self):
        self.assertEqual(201, (await self.register()).status_code)
        detected = await self.client.post(
            "/api/upload",
            files={"file": ("misleading.mp4", PNG_BYTES, "video/mp4")},
        )
        self.assertEqual(200, detected.status_code, detected.text)
        self.assertEqual("image/png", detected.json()["media"]["media_type"])
        self.assertTrue(detected.json()["path"].endswith(".png"))
        invalid = await self.client.post(
            "/api/upload",
            files={"file": ("fake.png", b"not-an-image", "image/png")},
        )
        self.assertEqual(422, invalid.status_code)
        self.settings.MAX_IMAGE_UPLOAD_MB = 1
        oversized = await self.client.post(
            "/api/upload",
            files={"file": ("huge.png", PNG_BYTES + b"0" * (1024 * 1024), "image/png")},
        )
        self.assertEqual(413, oversized.status_code)
        self.assertEqual([], list((Path(self.settings.OUTPUT_DIR) / "tmp").glob("*.upload")))

    async def test_cleanup_failure_is_audited_redacted_and_retryable(self):
        self.assertEqual(201, (await self.register()).status_code)
        uploaded = await self.client.post(
            "/api/upload", files={"file": ("retry.png", PNG_BYTES, "image/png")}
        )
        media_id = uuid.UUID(uploaded.json()["media"]["id"])
        await self.client.delete(f"/api/media/{media_id}")
        with patch(
            "app.media_cleanup.delete_stored_object",
            new=AsyncMock(side_effect=RuntimeError("secret-storage-detail")),
        ):
            self.assertEqual(1, await run_media_cleanup_once(self.database, self.settings, "cleanup-fail"))
        async with self.database.session_factory() as session:
            item = await session.get(MediaLibraryItem, media_id)
            self.assertEqual("retry", item.cleanup_status)
            self.assertEqual("RuntimeError", item.cleanup_last_error)
            self.assertNotIn("secret", item.cleanup_last_error)
            item.cleanup_next_attempt_at = datetime.now(timezone.utc)
            await session.commit()
        self.assertEqual(1, await run_media_cleanup_once(self.database, self.settings, "cleanup-retry"))
        async with self.database.session_factory() as session:
            self.assertIsNone(await session.get(MediaLibraryItem, media_id))
