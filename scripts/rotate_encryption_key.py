from __future__ import annotations

import argparse
import asyncio
import os

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import Settings, load_settings
from app.core.encryption import CredentialCipher
from app.db import DatabaseManager
from app.db.models import UserApiCredential


async def rotate_credentials(
    settings: Settings,
    new_version: str,
    new_key: str,
    *,
    batch_size: int = 100,
    dry_run: bool = False,
) -> int:
    Fernet(new_key.encode("ascii"))
    old_cipher = CredentialCipher.from_settings(settings)
    new_cipher = CredentialCipher(new_version, {
        new_version: new_key,
        settings.ENCRYPTION_KEY_VERSION: settings.ENCRYPTION_KEY,
    })
    manager = DatabaseManager(settings)
    rotated = 0
    try:
        if dry_run:
            offset = 0
            while True:
                async with manager.session_factory() as session:
                    rows = list(await session.scalars(
                        select(UserApiCredential)
                        .where(UserApiCredential.encryption_key_version != new_version)
                        .order_by(UserApiCredential.id).offset(offset).limit(batch_size)
                    ))
                    if not rows:
                        break
                    for row in rows:
                        plaintext = old_cipher.decrypt(row.encrypted_api_key, row.encryption_key_version)
                        plaintext = ""
                        rotated += 1
                    offset += len(rows)
            return rotated
        while True:
            async with manager.session_factory() as session:
                rows = list(await session.scalars(
                    select(UserApiCredential)
                    .where(UserApiCredential.encryption_key_version != new_version)
                    .order_by(UserApiCredential.id)
                    .limit(batch_size)
                ))
                if not rows:
                    break
                for row in rows:
                    plaintext = old_cipher.decrypt(row.encrypted_api_key, row.encryption_key_version)
                    row.encrypted_api_key, row.encryption_key_version = new_cipher.encrypt(plaintext)
                    plaintext = ""
                    rotated += 1
                await session.commit()
    finally:
        await manager.dispose()
    return rotated


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rotate encrypted API credentials in resumable batches")
    parser.add_argument("--dry-run", action="store_true", help="decrypt and validate without writing")
    parser.add_argument("--batch-size", type=int, default=100)
    return parser


async def async_main() -> None:
    args = build_parser().parse_args()
    new_key = os.environ.get("NEW_ENCRYPTION_KEY", "")
    new_version = os.environ.get("NEW_ENCRYPTION_KEY_VERSION", "")
    if not new_key or not new_version:
        raise SystemExit("NEW_ENCRYPTION_KEY and NEW_ENCRYPTION_KEY_VERSION are required")
    if not 1 <= args.batch_size <= 1000:
        raise SystemExit("--batch-size must be between 1 and 1000")
    count = await rotate_credentials(
        load_settings(), new_version, new_key, batch_size=args.batch_size, dry_run=args.dry_run
    )
    action = "validated" if args.dry_run else "rotated"
    print(f"{action} {count} credential(s); no secret values were printed")


if __name__ == "__main__":
    asyncio.run(async_main())
