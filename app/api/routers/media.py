from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.errors import APIError
from app.config import Settings
from app.core.rate_limit import enforce_rate_limit
from app.db import get_db_session
from app.db.models import MediaLibraryItem, SecurityAuditEvent, User
from app.media_security import (
    delete_stored_object,
    persist_spooled_media,
    safe_storage_path,
    spool_upload,
    validate_spooled_media,
)
from app.oss_client import download_file


router = APIRouter(tags=["media"])
def media_data(item: MediaLibraryItem) -> dict[str, Any]:
    return {
        "id": str(item.id), "user_id": str(item.user_id), "name": item.name, "file_type": item.file_type,
        "media_type": item.media_type, "file_size": item.file_size,
        "storage_path": item.storage_path, "storage_backend": item.storage_backend,
        "thumbnail_path": item.thumbnail_path,
        "source_type": item.source_type, "task_id": str(item.task_id) if item.task_id else None,
        "conversation_id": str(item.conversation_id) if item.conversation_id else None,
        "width": item.width, "height": item.height, "duration": item.duration,
        "metadata": item.metadata_json, "created_at": item.created_at.isoformat(),
        "signed_url": f"/api/media/{item.id}/content",
        "thumbnail_signed_url": f"/api/media/{item.id}/content?thumbnail=true" if item.thumbnail_path else None,
    }


async def owned_media(session: AsyncSession, user_id: uuid.UUID, item_id: uuid.UUID) -> MediaLibraryItem:
    item = await session.scalar(select(MediaLibraryItem).where(
        MediaLibraryItem.id == item_id,
        MediaLibraryItem.user_id == user_id,
        MediaLibraryItem.deleted_at.is_(None),
    ))
    if item is None:
        raise APIError(404, "media_not_found", "媒体不存在。")
    return item


@router.get("/api/media/library")
async def list_media(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)], file_type: str | None = None, source_type: str | None = None, limit: int = 100, offset: int = 0):
    statement = select(MediaLibraryItem).where(
        MediaLibraryItem.user_id == user.id,
        MediaLibraryItem.deleted_at.is_(None),
    )
    if file_type:
        statement = statement.where(MediaLibraryItem.file_type == file_type)
    if source_type:
        statement = statement.where(MediaLibraryItem.source_type == source_type)
    items = list(await session.scalars(statement.order_by(MediaLibraryItem.created_at.desc()).limit(min(max(limit, 1), 200)).offset(max(offset, 0))))
    return {"media": [media_data(item) for item in items], "has_more": len(items) >= limit, "count": len(items)}


@router.get("/api/media/library/mentions")
async def media_mentions(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)], limit: int = 10):
    items = list(await session.scalars(select(MediaLibraryItem).where(
        MediaLibraryItem.user_id == user.id,
        MediaLibraryItem.deleted_at.is_(None),
    ).order_by(MediaLibraryItem.created_at.desc()).limit(min(max(limit, 1), 20))))
    return {"items": [media_data(item) for item in items]}


@router.get("/api/media/library/stats")
async def media_stats(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    rows = await session.execute(select(MediaLibraryItem.file_type, MediaLibraryItem.source_type, func.count(), func.coalesce(func.sum(MediaLibraryItem.file_size), 0)).where(
        MediaLibraryItem.user_id == user.id,
        MediaLibraryItem.deleted_at.is_(None),
    ).group_by(MediaLibraryItem.file_type, MediaLibraryItem.source_type))
    result = {"total_items": 0, "total_size": 0, "total_images": 0, "total_videos": 0, "total_audios": 0, "total_uploaded": 0, "total_generated": 0}
    for file_type, source_type, count, size in rows:
        result["total_items"] += count
        result["total_size"] += size
        result[f"total_{file_type}s"] += count
        result[f"total_{source_type}"] += count
    return result


@router.post("/api/upload")
async def upload_media(
    request: Request,
    request_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    file: UploadFile = File(...),
):
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request, "upload", str(request_user.id), settings.RATE_LIMIT_UPLOAD_PER_MINUTE, 60
    )
    temp_path = None
    object_key = None
    storage_backend = "oss" if settings.OSS_ENABLED else "local"
    try:
        temp_path, size, header = await spool_upload(file, settings)
        media = await validate_spooled_media(temp_path, size, header, settings)
        object_key = f"users/{request_user.id}/uploads/{uuid.uuid4()}{media.extension}"
        storage_backend = await persist_spooled_media(temp_path, object_key, media, settings)
        filename = (file.filename or "upload").replace("\\", "/").split("/")[-1]
        filename = "".join(character for character in filename if character.isprintable())[:255] or "upload"
        item = MediaLibraryItem(
            user_id=request_user.id,
            name=filename,
            file_type=media.file_type,
            media_type=media.mime,
            file_size=media.size,
            storage_path=object_key,
            storage_backend=storage_backend,
            source_type="uploaded",
            width=media.width,
            height=media.height,
            duration=media.duration,
        )
        session.add(item)
        await session.commit()
        return {"success": True, "path": object_key, "media": media_data(item)}
    except Exception:
        if object_key:
            try:
                await delete_stored_object(settings, object_key, storage_backend)
            except Exception:
                # Preserve the original failure. The orphan scanner handles a
                # storage object that could not be compensated here.
                pass
        raise
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
        await file.close()


@router.get("/api/media/{item_id}/content")
async def media_content(item_id: uuid.UUID, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)], thumbnail: bool = False):
    item = await owned_media(session, user.id, item_id)
    path = item.thumbnail_path if thumbnail and item.thumbnail_path else item.storage_path
    expected = f"users/{user.id}/"
    if not path.replace("\\", "/").lstrip("/").startswith(expected):
        raise APIError(404, "media_not_found", "媒体不存在。")
    settings: Settings = request.app.state.settings
    if item.storage_backend == "oss":
        if not settings.OSS_ENABLED:
            raise APIError(503, "storage_unavailable", "对象存储暂不可用。")
        return Response(await download_file(path), media_type=item.media_type)
    if item.storage_backend != "local":
        raise APIError(503, "storage_unavailable", "未知存储后端。")
    candidate = safe_storage_path(settings, path)
    if not candidate.is_file():
        raise APIError(404, "media_not_found", "媒体文件不存在。")
    return FileResponse(candidate, media_type="image/jpeg" if thumbnail else item.media_type, filename=item.name)


@router.delete("/api/media/{item_id}")
async def remove_media(
    item_id: uuid.UUID,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    item = await owned_media(session, user.id, item_id)
    item.deleted_at = datetime.now(timezone.utc)
    item.cleanup_status = "pending"
    item.cleanup_next_attempt_at = datetime.now(timezone.utc)
    session.add(SecurityAuditEvent(
        user_id=user.id,
        event_type="media_delete_requested",
        outcome="accepted",
        request_id=request.headers.get("X-Request-ID"),
        details={"media_id": str(item.id)},
    ))
    await session.flush()
    return {"success": True}
