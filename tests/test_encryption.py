from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import load_settings
from app.core.encryption import CredentialCipher, SecretDecryptionError
from app.db import DatabaseManager
from app.db.base import Base
from app.db.models import User, UserApiCredential
from scripts.rotate_encryption_key import rotate_credentials


class EncryptionRotationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        path = (Path(self.tempdir.name) / "rotation.db").as_posix()
        self.settings = load_settings(APP_ENV="test", DATABASE_URL=f"sqlite+aiosqlite:///{path}")
        self.manager = DatabaseManager(self.settings)
        async with self.manager.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        cipher = CredentialCipher.from_settings(self.settings)
        encrypted, version = cipher.encrypt("rotate-me")
        async with self.manager.session_factory() as session:
            user = User(
                username="owner", username_normalized="owner", email="owner@example.com",
                email_normalized="owner@example.com", password_hash="hash",
            )
            session.add(user)
            await session.flush()
            session.add(UserApiCredential(
                user_id=user.id, name="one", provider_type="microflow",
                base_url="https://example.com", encrypted_api_key=encrypted,
                encryption_key_version=version,
            ))
            await session.commit()

    async def asyncTearDown(self):
        await self.manager.dispose()
        self.tempdir.cleanup()

    async def test_rotation_dry_run_then_resumable_write(self):
        new_key = Fernet.generate_key().decode("ascii")
        self.assertEqual(1, await rotate_credentials(self.settings, "v2", new_key, dry_run=True))
        async with self.manager.session_factory() as session:
            row = await session.scalar(select(UserApiCredential))
            self.assertEqual("v1", row.encryption_key_version)

        self.assertEqual(1, await rotate_credentials(self.settings, "v2", new_key, batch_size=1))
        async with self.manager.session_factory() as session:
            row = await session.scalar(select(UserApiCredential))
            self.assertEqual("v2", row.encryption_key_version)
            self.assertEqual("rotate-me", CredentialCipher("v2", {"v2": new_key}).decrypt(row.encrypted_api_key, "v2"))
        self.assertEqual(0, await rotate_credentials(self.settings, "v2", new_key))

    def test_wrong_version_or_ciphertext_has_generic_error(self):
        cipher = CredentialCipher.from_settings(self.settings)
        with self.assertRaises(SecretDecryptionError):
            cipher.decrypt("not-a-token", "v1")
        with self.assertRaises(SecretDecryptionError):
            cipher.decrypt("not-a-token", "missing")
