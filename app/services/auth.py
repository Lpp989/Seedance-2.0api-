from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.api.errors import APIError
from app.config import Settings
from app.core.security import (
    hash_password,
    hash_refresh_token,
    issue_access_token,
    new_refresh_token,
    normalize_email,
    normalize_username,
    validate_password,
    verify_password,
)
from app.db.models import User, UserSession
from app.db.repositories import AuthRepository


@dataclass(frozen=True)
class RequestSecurityContext:
    request_id: str | None
    ip_prefix: str | None
    user_agent_hash: str | None


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    user: User
    session: UserSession


class RefreshReplayDetected(APIError):
    pass


class AuthService:
    def __init__(self, repository: AuthRepository, settings: Settings):
        self.repository = repository
        self.settings = settings

    async def register(
        self,
        username: str,
        email: str,
        password: str,
        context: RequestSecurityContext,
    ) -> TokenPair:
        if not self.settings.REGISTRATION_ENABLED:
            raise APIError(403, "registration_disabled", "当前未开放新用户注册。")
        normalized_username = normalize_username(username)
        normalized_email = normalize_email(email)
        validate_password(password, username)
        if await self.repository.find_user(normalized_username) or await self.repository.find_user(normalized_email):
            raise APIError(409, "registration_conflict", "无法使用该用户名或邮箱注册。")
        user = await self.repository.create_user(
            username=username.strip(),
            username_normalized=normalized_username,
            email=email.strip(),
            email_normalized=normalized_email,
            password_hash=hash_password(password),
        )
        pair = await self._new_session(user, uuid.uuid4(), context)
        await self.repository.add_audit(
            "registration",
            "success",
            user_id=user.id,
            request_id=context.request_id,
            ip_prefix=context.ip_prefix,
            user_agent_hash=context.user_agent_hash,
        )
        return pair

    async def login(
        self, identifier: str, password: str, context: RequestSecurityContext
    ) -> TokenPair:
        user = await self.repository.find_user(normalize_username(identifier))
        if user is None or not verify_password(password, user.password_hash):
            await self.repository.add_audit(
                "login", "failure", user_id=user.id if user else None, ip_prefix=context.ip_prefix
            )
            raise APIError(401, "invalid_credentials", "用户名、邮箱或密码不正确。")
        if not user.is_active:
            await self.repository.add_audit("login", "blocked", user_id=user.id)
            raise APIError(403, "account_disabled", "账号当前不可用。")
        pair = await self._new_session(user, uuid.uuid4(), context)
        await self.repository.add_audit("login", "success", user_id=user.id)
        return pair

    async def rotate(
        self, refresh_token: str, context: RequestSecurityContext
    ) -> TokenPair:
        now = datetime.now(timezone.utc)
        token_hash = hash_refresh_token(self.settings, refresh_token)
        current = await self.repository.get_session_by_hash(token_hash, for_update=True)
        if current is None:
            raise APIError(401, "invalid_refresh_token", "会话已失效，请重新登录。")
        if current.revoked_at is not None:
            await self.repository.revoke_family(current.family_id, now)
            await self.repository.add_audit(
                "refresh_replay",
                "blocked",
                user_id=current.user_id,
                request_id=context.request_id,
                ip_prefix=context.ip_prefix,
                user_agent_hash=context.user_agent_hash,
            )
            raise RefreshReplayDetected(
                401, "refresh_token_replayed", "检测到旧会话令牌重放，已撤销该登录会话。"
            )
        expires_at = current.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            current.revoked_at = now
            raise APIError(401, "invalid_refresh_token", "会话已过期，请重新登录。")
        user = await self.repository.get_user(current.user_id)
        if user is None or not user.is_active:
            await self.repository.revoke_family(current.family_id, now)
            raise APIError(403, "account_disabled", "账号当前不可用。")
        pair = await self._new_session(user, current.family_id, context)
        current.revoked_at = now
        current.last_used_at = now
        current.replaced_by_session_id = pair.session.id
        return pair

    async def _new_session(
        self, user: User, family_id: uuid.UUID, context: RequestSecurityContext
    ) -> TokenPair:
        refresh_token = new_refresh_token()
        session = await self.repository.create_session(
            user_id=user.id,
            family_id=family_id,
            refresh_token_hash=hash_refresh_token(self.settings, refresh_token),
            expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=self.settings.REFRESH_TOKEN_TTL_SECONDS),
            user_agent_hash=context.user_agent_hash,
            ip_prefix=context.ip_prefix,
        )
        return TokenPair(
            access_token=issue_access_token(self.settings, user.id, session.id),
            refresh_token=refresh_token,
            user=user,
            session=session,
        )
