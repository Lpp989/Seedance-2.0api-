from __future__ import annotations

import argparse
import asyncio
import getpass
import os

from app.config import load_settings
from app.core.security import hash_password, normalize_email, normalize_username, validate_password
from app.db import DatabaseManager
from app.db.repositories import AuthRepository


async def create_admin(username: str, email: str, password: str) -> str:
    settings = load_settings()
    validate_password(password, username)
    database = DatabaseManager(settings)
    try:
        async with database.session_factory() as session:
            repository = AuthRepository(session)
            normalized_username = normalize_username(username)
            normalized_email = normalize_email(email)
            if await repository.find_user(normalized_username) or await repository.find_user(normalized_email):
                raise RuntimeError("用户名或邮箱已存在")
            user = await repository.create_user(
                username=username.strip(),
                username_normalized=normalized_username,
                email=email.strip(),
                email_normalized=normalized_email,
                password_hash=hash_password(password),
                is_admin=True,
                registration_source="admin_cli",
            )
            await repository.add_audit("admin_created", "success", user_id=user.id)
            await session.commit()
            return str(user.id)
    finally:
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Seedance administrator")
    parser.add_argument("--username", default=os.getenv("ADMIN_USERNAME"))
    parser.add_argument("--email", default=os.getenv("ADMIN_EMAIL"))
    args = parser.parse_args()
    username = args.username or input("Admin username: ").strip()
    email = args.email or input("Admin email: ").strip()
    password = os.getenv("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    user_id = asyncio.run(create_admin(username, email, password))
    print(f"Administrator created: {user_id}")


if __name__ == "__main__":
    main()
