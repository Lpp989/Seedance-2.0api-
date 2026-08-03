from __future__ import annotations

from typing import Annotated

from fastapi import Cookie, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import APIError
from app.config import Settings
from app.core.cookies import ACCESS_COOKIE
from app.core.security import decode_access_token
from app.db import get_db_session
from app.db.models import User
from app.db.repositories import AuthRepository


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    access_token: Annotated[str | None, Cookie(alias=ACCESS_COOKIE)] = None,
) -> User:
    if not access_token:
        raise APIError(401, "authentication_required", "请先登录。")
    settings: Settings = request.app.state.settings
    user_id, _session_id = decode_access_token(settings, access_token)
    user = await AuthRepository(session).get_user(user_id)
    if user is None:
        raise APIError(401, "authentication_required", "登录已失效，请重新登录。")
    if not user.is_active:
        raise APIError(403, "account_disabled", "账号当前不可用。")
    request.state.current_user = user
    request.state.current_user_id = str(user.id)
    return user


async def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if not user.is_admin:
        raise APIError(403, "admin_required", "需要管理员权限。")
    return user
