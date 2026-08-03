from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import DatabaseManager
from app.db.models import MediaLibraryItem, SecurityAuditEvent
from app.media_security import delete_stored_object


async def claim_media_cleanup(
    session: AsyncSession,
    owner: str,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    current = now or datetime.now(timezone.utc)
    statement = (
        select(MediaLibraryItem)
        .where(
            MediaLibraryItem.deleted_at.is_not(None),
            MediaLibraryItem.cleanup_status.in_(("pending", "retry", "processing")),
            or_(
                MediaLibraryItem.cleanup_next_attempt_at.is_(None),
                MediaLibraryItem.cleanup_next_attempt_at <= current,
            ),
            or_(
                MediaLibraryItem.cleanup_lease_expires_at.is_(None),
                MediaLibraryItem.cleanup_lease_expires_at < current,
            ),
        )
        .order_by(MediaLibraryItem.cleanup_next_attempt_at.asc().nullsfirst())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    items = list(await session.scalars(statement))
    for item in items:
        item.cleanup_status = "processing"
        item.cleanup_lease_owner = owner
        item.cleanup_lease_expires_at = current + timedelta(minutes=5)
    await session.flush()
    return [item.id for item in items]


async def process_media_cleanup(
    manager: DatabaseManager,
    settings: Settings,
    item_id: uuid.UUID,
    owner: str,
) -> None:
    async with manager.session_factory() as session:
        item = await session.scalar(select(MediaLibraryItem).where(
            MediaLibraryItem.id == item_id,
            MediaLibraryItem.cleanup_lease_owner == owner,
            MediaLibraryItem.deleted_at.is_not(None),
        ))
        if item is None:
            return
        user_id = item.user_id
        paths = [item.storage_path, item.thumbnail_path]
        backend = item.storage_backend
    try:
        for path in paths:
            if path:
                clean = path.replace("\\", "/").lstrip("/")
                if not clean.startswith(f"users/{user_id}/"):
                    raise ValueError("object ownership mismatch")
                await delete_stored_object(settings, clean, backend)
    except Exception as exc:
        async with manager.session_factory() as session:
            item = await session.scalar(select(MediaLibraryItem).where(
                MediaLibraryItem.id == item_id,
                MediaLibraryItem.cleanup_lease_owner == owner,
            ))
            if item:
                item.cleanup_attempt_count += 1
                item.cleanup_status = "retry"
                item.cleanup_last_error = type(exc).__name__[:200]
                delay = min(3600, 2 ** min(item.cleanup_attempt_count, 10))
                item.cleanup_next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                item.cleanup_lease_owner = None
                item.cleanup_lease_expires_at = None
                session.add(SecurityAuditEvent(
                    user_id=item.user_id,
                    event_type="media_cleanup_failed",
                    outcome="retry",
                    details={"media_id": str(item.id), "error_type": type(exc).__name__},
                ))
                await session.commit()
        return
    async with manager.session_factory() as session:
        item = await session.scalar(select(MediaLibraryItem).where(
            MediaLibraryItem.id == item_id,
            MediaLibraryItem.cleanup_lease_owner == owner,
        ))
        if item:
            session.add(SecurityAuditEvent(
                user_id=item.user_id,
                event_type="media_cleanup_completed",
                outcome="success",
                details={"media_id": str(item.id)},
            ))
            await session.delete(item)
            await session.commit()


async def run_media_cleanup_once(
    manager: DatabaseManager,
    settings: Settings,
    owner: str,
) -> int:
    async with manager.session_factory() as session:
        item_ids = await claim_media_cleanup(session, owner)
        await session.commit()
    for item_id in item_ids:
        await process_media_cleanup(manager, settings, item_id, owner)
    return len(item_ids)
