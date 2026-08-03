from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Conversation(TimestampMixin, Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新对话")
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    last_task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))

    __table_args__ = (Index("ix_conversations_user_updated", "user_id", "updated_at"),)


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt: Mapped[str | None] = mapped_column(Text)
    input_path: Mapped[str | None] = mapped_column(Text)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("user_api_credentials.id", ondelete="SET NULL"))
    provider_type: Mapped[str | None] = mapped_column(String(50))
    upstream_model: Mapped[str | None] = mapped_column(String(200))
    upstream_task_id: Mapped[str | None] = mapped_column(Text, index=True)
    provider_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    request_payload_redacted: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    response_payload_redacted: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False, default=dict)
    mapping_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("provider_mappings.id", ondelete="SET NULL"))
    mapping_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="processing")
    ratio: Mapped[str] = mapped_column(String(20), nullable=False, default="16:9")
    duration: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    resolution: Mapped[str] = mapped_column(String(20), nullable=False, default="720p")
    generate_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    watermark: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    content_inputs: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    video_url: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    submission_key: Mapped[str | None] = mapped_column(String(128))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    finalization_lock: Mapped[str | None] = mapped_column(String(64))
    finalization_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_provider_error: Mapped[str | None] = mapped_column(String(200))
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    actual_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    usage_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("user_id", "submission_key", name="uq_tasks_user_submission_key"),
        Index("ix_tasks_request_fingerprint_created", "request_fingerprint", "created_at"),
        Index("ix_tasks_user_created", "user_id", "created_at"),
        Index("ix_tasks_user_credential_created", "user_id", "credential_id", "created_at"),
        Index("ix_tasks_active", "status", "created_at"),
        Index("ix_tasks_worker_due", "status", "next_poll_at", "lease_expires_at"),
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL")
    )
    video_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("role IN ('user', 'system')", name="role_allowed"),
        Index("ix_chat_messages_conversation_created", "conversation_id", "created_at"),
    )


class MediaLibraryItem(TimestampMixin, Base):
    __tablename__ = "media_library"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    media_type: Mapped[str | None] = mapped_column(String(100))
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(20), nullable=False, default="local")
    thumbnail_path: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration: Mapped[int | None] = mapped_column(Integer)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON_TYPE, nullable=False, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleanup_status: Mapped[str | None] = mapped_column(String(20))
    cleanup_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cleanup_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleanup_last_error: Mapped[str | None] = mapped_column(String(200))
    cleanup_lease_owner: Mapped[str | None] = mapped_column(String(100))
    cleanup_lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("file_type IN ('image', 'video', 'audio')", name="file_type_allowed"),
        CheckConstraint("source_type IN ('uploaded', 'generated')", name="source_type_allowed"),
        Index("ix_media_library_user_created", "user_id", "created_at"),
        Index("ix_media_library_task_source", "task_id", "source_type"),
        Index("ix_media_cleanup_due", "cleanup_status", "cleanup_next_attempt_at", "cleanup_lease_expires_at"),
        Index("uq_media_generated_task", "task_id", unique=True, postgresql_where=text("task_id IS NOT NULL AND source_type = 'generated'"), sqlite_where=text("task_id IS NOT NULL AND source_type = 'generated'")),
    )
