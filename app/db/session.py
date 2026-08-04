from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings


def build_engine(database_url: str, settings: Settings | None = None) -> AsyncEngine:
    options: dict[str, Any] = {"pool_pre_ping": True}
    if database_url.startswith("postgresql+"):
        options.update(
            pool_size=settings.DB_POOL_SIZE if settings else 10,
            max_overflow=settings.DB_MAX_OVERFLOW if settings else 20,
            pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS if settings else 30,
            pool_recycle=settings.DB_POOL_RECYCLE_SECONDS if settings else 3600,
        )
    return create_async_engine(database_url, **options)


class DatabaseManager:
    def __init__(self, settings: Settings, engine: AsyncEngine | None = None):
        self.engine = engine or build_engine(settings.DATABASE_URL, settings)
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def ping(self) -> bool:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    manager: DatabaseManager = request.app.state.database
    async with manager.session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
