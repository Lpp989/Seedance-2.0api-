from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChatMessage, Conversation, MediaLibraryItem, Task


class BusinessRepository:
    """Initial SQLAlchemy repository used by P1 integration tests and P3 routes."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_conversation(self, user_id: uuid.UUID, title: str) -> Conversation:
        conversation = Conversation(user_id=user_id, title=title)
        self.session.add(conversation)
        await self.session.flush()
        return conversation

    async def list_conversations(self, user_id: uuid.UUID, limit: int = 50) -> list[Conversation]:
        result = await self.session.scalars(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
        )
        return list(result)

    async def get_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation | None:
        return await self.session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )

    async def delete_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            delete(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def create_message(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, role: str, text: str
    ) -> ChatMessage:
        message = ChatMessage(
            user_id=user_id,
            conversation_id=conversation_id,
            role=role,
            text=text,
        )
        self.session.add(message)
        await self.session.flush()
        return message

    async def create_task(self, user_id: uuid.UUID, model: str, prompt: str) -> Task:
        task = Task(user_id=user_id, model=model, prompt=prompt)
        self.session.add(task)
        await self.session.flush()
        return task

    async def create_media(
        self,
        user_id: uuid.UUID,
        name: str,
        file_type: str,
        storage_path: str,
        source_type: str,
    ) -> MediaLibraryItem:
        media = MediaLibraryItem(
            user_id=user_id,
            name=name,
            file_type=file_type,
            storage_path=storage_path,
            source_type=source_type,
        )
        self.session.add(media)
        await self.session.flush()
        return media
