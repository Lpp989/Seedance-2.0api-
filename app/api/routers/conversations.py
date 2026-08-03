from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.errors import APIError
from app.db import get_db_session
from app.db.models import ChatMessage, Conversation, MediaLibraryItem, Task, User
from app.db.repositories import BusinessRepository
from app.schemas import CreateConversationRequest, SaveMessageRequest, UpdateConversationRequest


router = APIRouter(tags=["conversations"])


def conversation_data(item: Conversation) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "user_id": str(item.user_id),
        "title": item.title,
        "thumbnail_url": item.thumbnail_url,
        "last_task_id": str(item.last_task_id) if item.last_task_id else None,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def message_data(item: ChatMessage) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "conversation_id": str(item.conversation_id),
        "user_id": str(item.user_id),
        "role": item.role,
        "text": item.text,
        "attachments": item.attachments,
        "task_id": str(item.task_id) if item.task_id else None,
        "video_url": item.video_url,
        "created_at": item.created_at.isoformat(),
    }


async def owned_conversation(
    repository: BusinessRepository, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation:
    conversation = await repository.get_conversation(user_id, conversation_id)
    if conversation is None:
        raise APIError(404, "conversation_not_found", "对话不存在。")
    return conversation


@router.post("/api/conversations")
async def create_conversation(
    payload: CreateConversationRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    conversation = await BusinessRepository(session).create_conversation(user.id, payload.title)
    return {"success": True, "conversation": conversation_data(conversation)}


@router.get("/api/conversations")
async def list_conversations(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = 50,
):
    items = await BusinessRepository(session).list_conversations(user.id, min(max(limit, 1), 100))
    return {"conversations": [conversation_data(item) for item in items]}


@router.get("/api/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = 20,
    before: str | None = None,
):
    repository = BusinessRepository(session)
    await owned_conversation(repository, user.id, conversation_id)
    statement = select(ChatMessage).where(
        ChatMessage.user_id == user.id, ChatMessage.conversation_id == conversation_id
    )
    if before:
        statement = statement.where(ChatMessage.created_at < before)
    result = list(
        await session.scalars(
            statement.order_by(ChatMessage.created_at.desc()).limit(min(max(limit, 1), 100))
        )
    )
    result.reverse()
    return {
        "messages": [message_data(item) for item in result],
        "has_more": len(result) >= limit,
        "oldest_cursor": result[0].created_at.isoformat() if result else None,
    }


@router.post("/api/messages")
async def create_message(
    payload: SaveMessageRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    try:
        conversation_id = uuid.UUID(payload.conversation_id)
        task_id = uuid.UUID(payload.task_id) if payload.task_id else None
    except ValueError as exc:
        raise APIError(404, "conversation_not_found", "对话不存在。") from exc
    repository = BusinessRepository(session)
    await owned_conversation(repository, user.id, conversation_id)
    if task_id and await session.scalar(
        select(Task.id).where(Task.id == task_id, Task.user_id == user.id)
    ) is None:
        raise APIError(404, "task_not_found", "任务不存在。")
    attachment_ids = []
    for attachment in payload.attachments or []:
        try:
            if attachment.get("id"):
                attachment_ids.append(uuid.UUID(str(attachment["id"])))
        except ValueError as exc:
            raise APIError(404, "media_not_found", "媒体不存在。") from exc
    if attachment_ids:
        owned = set(
            await session.scalars(
                select(MediaLibraryItem.id).where(
                    MediaLibraryItem.user_id == user.id,
                    MediaLibraryItem.id.in_(attachment_ids),
                    MediaLibraryItem.deleted_at.is_(None),
                )
            )
        )
        if owned != set(attachment_ids):
            raise APIError(404, "media_not_found", "媒体不存在。")
    message = ChatMessage(
        conversation_id=conversation_id,
        user_id=user.id,
        role=payload.role,
        text=payload.text,
        attachments=payload.attachments,
        task_id=task_id,
        video_url=payload.video_url,
    )
    session.add(message)
    await session.flush()
    return {"success": True, "message": message_data(message)}


@router.patch("/api/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: uuid.UUID,
    payload: UpdateConversationRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    repository = BusinessRepository(session)
    conversation = await owned_conversation(repository, user.id, conversation_id)
    if payload.title is not None:
        conversation.title = payload.title
    if payload.thumbnail_url is not None:
        conversation.thumbnail_url = payload.thumbnail_url
    await session.flush()
    return {"success": True, "conversation": conversation_data(conversation)}


@router.delete("/api/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    if not await BusinessRepository(session).delete_conversation(user.id, conversation_id):
        raise APIError(404, "conversation_not_found", "对话不存在。")
    return {"success": True, "message": "对话已删除"}
