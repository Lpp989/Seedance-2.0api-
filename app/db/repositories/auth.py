from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SecurityAuditEvent, User, UserSession


class AuthRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def find_user(self, normalized_identifier: str) -> User | None:
        return await self.session.scalar(
            select(User).where(
                or_(
                    User.username_normalized == normalized_identifier,
                    User.email_normalized == normalized_identifier,
                ),
                User.deleted_at.is_(None),
            )
        )

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        return await self.session.scalar(
            select(User).where(User.id == user_id, User.deleted_at.is_(None))
        )

    async def create_user(
        self,
        username: str,
        username_normalized: str,
        email: str,
        email_normalized: str,
        password_hash: str,
        *,
        is_admin: bool = False,
        registration_source: str = "public",
    ) -> User:
        user = User(
            username=username,
            username_normalized=username_normalized,
            email=email,
            email_normalized=email_normalized,
            password_hash=password_hash,
            is_admin=is_admin,
            registration_source=registration_source,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def create_session(
        self,
        user_id: uuid.UUID,
        family_id: uuid.UUID,
        refresh_token_hash: str,
        expires_at: datetime,
        user_agent_hash: str | None,
        ip_prefix: str | None,
    ) -> UserSession:
        session = UserSession(
            user_id=user_id,
            family_id=family_id,
            refresh_token_hash=refresh_token_hash,
            expires_at=expires_at,
            user_agent_hash=user_agent_hash,
            ip_prefix=ip_prefix,
        )
        self.session.add(session)
        await self.session.flush()
        return session

    async def get_session_by_hash(self, token_hash: str, *, for_update: bool = False) -> UserSession | None:
        statement = select(UserSession).where(UserSession.refresh_token_hash == token_hash)
        if for_update:
            statement = statement.with_for_update()
        return await self.session.scalar(statement)

    async def revoke_family(self, family_id: uuid.UUID, now: datetime) -> None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.family_id == family_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def revoke_all(self, user_id: uuid.UUID, now: datetime) -> None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def add_audit(
        self,
        event_type: str,
        outcome: str,
        *,
        user_id: uuid.UUID | None = None,
        request_id: str | None = None,
        ip_prefix: str | None = None,
        user_agent_hash: str | None = None,
        details: dict | None = None,
    ) -> None:
        self.session.add(
            SecurityAuditEvent(
                user_id=user_id,
                event_type=event_type,
                outcome=outcome,
                request_id=request_id,
                ip_prefix=ip_prefix,
                user_agent_hash=user_agent_hash,
                details=details or {},
            )
        )
