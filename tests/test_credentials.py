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
from app.db.models import UserApiCredential
from app.factory import create_app
from tests.test_auth import InMemoryRedisManager


async def public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


class CredentialAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        path = (Path(self.tempdir.name) / "credentials.db").as_posix()
        self.settings = load_settings(
            APP_ENV="test", DATABASE_URL=f"sqlite+aiosqlite:///{path}",
            OUTPUT_DIR=str(Path(self.tempdir.name) / "outputs"), START_EMBEDDED_WORKER=False,
        )
        self.database = DatabaseManager(self.settings)
        async with self.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.app = create_app(self.settings, database_manager=self.database, redis_manager=InMemoryRedisManager())
        self.app.state.provider_resolver = public_resolver
        self.probed_keys: list[str] = []

        async def probe(_url: str, key: str) -> tuple[bool, str]:
            self.probed_keys.append(key)
            return True, "连接测试通过（未创建任务）"

        self.app.state.provider_probe = probe
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        response = await self.client.post("/api/auth/register", json={
            "username": "alice", "email": "alice@example.com", "password": "Secure123",
        })
        self.assertEqual(201, response.status_code, response.text)

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.database.dispose()
        self.tempdir.cleanup()

    async def create_credential(self, name: str, key: str, default: bool = False):
        return await self.client.post("/api/settings/api-credentials", json={
            "name": name, "provider_type": "microflow", "base_url": "https://api.example.com/v1",
            "api_key": key, "is_default": default,
        })

    async def test_two_credentials_defaults_masking_and_key_overwrite(self):
        first = await self.create_credential("primary", "secret-first")
        second = await self.create_credential("backup", "secret-second", True)
        self.assertEqual(201, first.status_code, first.text)
        self.assertEqual(201, second.status_code, second.text)
        payload = second.json()
        serialized = second.text
        self.assertEqual("••••••••", payload["key_mask"])
        for forbidden in ("secret-second", "encrypted_api_key", "encryption_key_version"):
            self.assertNotIn(forbidden, serialized)

        listed = (await self.client.get("/api/settings/api-credentials")).json()
        self.assertEqual(2, len(listed))
        self.assertEqual(1, sum(item["is_default"] for item in listed))
        self.assertTrue(next(item for item in listed if item["name"] == "backup")["is_default"])
        self.assertTrue((await self.client.get("/api/auth/me")).json()["has_api_credentials"])

        first_id = first.json()["id"]
        async with self.database.session_factory() as session:
            before = await session.scalar(select(UserApiCredential).where(UserApiCredential.id == uuid.UUID(first_id)))
            old_ciphertext = before.encrypted_api_key
            self.assertNotEqual("secret-first", old_ciphertext)
        unchanged = await self.client.put(f"/api/settings/api-credentials/{first_id}", json={"name": "renamed"})
        self.assertEqual(200, unchanged.status_code, unchanged.text)
        async with self.database.session_factory() as session:
            after = await session.scalar(select(UserApiCredential).where(UserApiCredential.id == uuid.UUID(first_id)))
            self.assertEqual(old_ciphertext, after.encrypted_api_key)
        replaced = await self.client.put(f"/api/settings/api-credentials/{first_id}", json={"api_key": "replacement-secret"})
        self.assertEqual(200, replaced.status_code, replaced.text)
        self.assertNotIn("replacement-secret", replaced.text)

    async def test_name_constraint_models_test_and_soft_delete(self):
        created = await self.create_credential("primary", "credential-secret")
        credential_id = created.json()["id"]
        duplicate = await self.create_credential("primary", "different")
        self.assertEqual(409, duplicate.status_code)

        model = await self.client.post(f"/api/settings/api-credentials/{credential_id}/models", json={
            "display_name": "Seedance", "upstream_model": "seedance-v1",
        })
        self.assertEqual(201, model.status_code, model.text)
        self.assertEqual(1, len((await self.client.get(f"/api/settings/api-credentials/{credential_id}/models")).json()))
        tested = await self.client.post(f"/api/settings/api-credentials/{credential_id}/test")
        self.assertEqual(200, tested.status_code, tested.text)
        self.assertEqual(["credential-secret"], self.probed_keys)
        self.assertNotIn("credential-secret", tested.text)

        self.assertEqual(200, (await self.client.delete(f"/api/settings/api-credentials/{credential_id}")).status_code)
        self.assertEqual([], (await self.client.get("/api/settings/api-credentials")).json())
        self.assertFalse((await self.client.get("/api/auth/me")).json()["has_api_credentials"])

    async def test_plaintext_secret_is_absent_from_database_response_and_failed_probe(self):
        secret = "never-persist-in-plaintext"
        rejected = await self.client.post("/api/settings/api-credentials", json={
            "name": "bad-extra", "provider_type": "microflow",
            "base_url": "https://api.example.com", "api_key": "safe-key-field",
            "extra_config": {"access_token": secret},
        })
        self.assertEqual(422, rejected.status_code)
        created = await self.create_credential("safe", secret)
        credential_id = created.json()["id"]

        async def failed_probe(_url: str, key: str):
            raise RuntimeError(f"upstream failure {key}")

        self.app.state.provider_probe = failed_probe
        tested = await self.client.post(f"/api/settings/api-credentials/{credential_id}/test")
        self.assertEqual(200, tested.status_code)
        self.assertNotIn(secret, tested.text)
        async with self.database.session_factory() as session:
            row = await session.scalar(select(UserApiCredential).where(UserApiCredential.id == uuid.UUID(credential_id)))
            self.assertNotIn(secret, row.encrypted_api_key)

    async def test_cross_user_cannot_view_test_modify_or_delete(self):
        created = await self.create_credential("private", "alice-secret")
        credential_id = created.json()["id"]
        other = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        try:
            self.assertEqual(201, (await other.post("/api/auth/register", json={
                "username": "bob", "email": "bob@example.com", "password": "Secure123",
            })).status_code)
            self.assertEqual([], (await other.get("/api/settings/api-credentials")).json())
            responses = [
                await other.put(f"/api/settings/api-credentials/{credential_id}", json={"name": "stolen"}),
                await other.post(f"/api/settings/api-credentials/{credential_id}/test"),
                await other.delete(f"/api/settings/api-credentials/{credential_id}"),
                await other.get(f"/api/settings/api-credentials/{credential_id}/models"),
            ]
            self.assertTrue(all(response.status_code == 404 for response in responses))
        finally:
            await other.aclose()

    async def test_mapping_save_creates_immutable_versions(self):
        mapping = {
            "schema_version": "1.0",
            "auth": {"kind": "bearer"},
            "create": {"method": "POST", "path": "/tasks", "body": {"prompt": "{{prompt}}"}},
            "query": {"method": "GET", "path": "/tasks/{{upstream_task_id}}"},
            "response": {"task_id_path": "data.id", "status_path": "data.status"},
        }
        self.assertEqual(200, (await self.client.post("/api/provider-mappings/validate", json=mapping)).status_code)
        seed_id = uuid.uuid4()
        first = await self.client.put(f"/api/provider-mappings/{seed_id}", json={
            "name": "My REST", "protocol_key": "my_rest", "mapping": mapping,
        })
        second = await self.client.put(f"/api/provider-mappings/{first.json()['id']}", json={
            "name": "My REST 2", "protocol_key": "my_rest", "mapping": mapping,
        })
        self.assertEqual(1, first.json()["version"])
        self.assertEqual(2, second.json()["version"])
        invalid = await self.client.post("/api/provider-mappings/validate", json={
            **mapping, "verify_tls": False,
        })
        self.assertEqual(422, invalid.status_code)
        self.assertEqual("invalid_provider_mapping", invalid.json()["error"]["code"])
        preview = await self.client.post("/api/provider-mappings/test", json={
            "mapping": mapping, "variables": {"prompt": "safe preview", "model": "demo"},
        })
        self.assertFalse(preview.json()["created_task"])
        imported = await self.client.post("/api/provider-mappings/import", json={
            "source_type": "openapi", "document": {"paths": {"/jobs": {"post": {}}, "/jobs/{id}": {"get": {}}}},
        })
        self.assertEqual("draft", imported.json()["validation_status"])
        samples = [
            {"data": {"id": "1", "status": "running"}},
            {"data": {"id": "1", "status": "succeeded", "result_url": "https://cdn.example/video"}},
            {"data": {"id": "2", "status": "failed"}},
        ]
        verify = await self.client.post(f"/api/provider-mappings/{second.json()['id']}/verify", json={
            "confirmed_by_user": True, "samples": samples,
        })
        self.assertEqual("flow_verified", verify.json()["validation_status"])
        self.assertFalse(verify.json()["network_called"])
