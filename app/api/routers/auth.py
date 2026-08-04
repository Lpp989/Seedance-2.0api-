from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.errors import APIError
from app.api.schemas import AuthResponse, LoginRequest, RegisterRequest, UserResponse
from app.config import Settings
from app.core.cookies import REFRESH_COOKIE, clear_auth_cookies, set_auth_cookies
from app.core.rate_limit import enforce_rate_limit
from app.core.security import hash_refresh_token, hash_user_agent, minimize_ip
from app.db import get_db_session
from app.db.models import User, UserApiCredential
from app.db.repositories import AuthRepository
from app.services.auth import AuthService, RefreshReplayDetected, RequestSecurityContext, TokenPair


router = APIRouter(prefix="/api/auth", tags=["auth"])


def security_context(request: Request) -> RequestSecurityContext:
    return RequestSecurityContext(
        request_id=request.headers.get("X-Request-ID"),
        ip_prefix=minimize_ip(request.client.host if request.client else None),
        user_agent_hash=hash_user_agent(request.headers.get("user-agent")),
    )


def user_response(user: User, has_api_credentials: bool = False) -> UserResponse:
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        is_admin=user.is_admin,
        has_api_credentials=has_api_credentials,
    )


def apply_pair(response: Response, settings: Settings, pair: TokenPair) -> AuthResponse:
    set_auth_cookies(response, settings, pair.access_token, pair.refresh_token)
    return AuthResponse(user=user_response(pair.user))


@router.post("/register", response_model=AuthResponse, status_code=201)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthResponse:
    context = security_context(request)
    settings: Settings = request.app.state.settings
    if not settings.REGISTRATION_ENABLED:
        raise APIError(403, "registration_disabled", "新用户注册暂未开放。")
    await enforce_rate_limit(
        request, "register", context.ip_prefix or "unknown", settings.RATE_LIMIT_REGISTER_PER_HOUR, 3600
    )
    try:
        pair = await AuthService(AuthRepository(session), settings).register(
            payload.username, str(payload.email), payload.password, context
        )
    except IntegrityError as exc:
        await session.rollback()
        raise APIError(409, "registration_conflict", "无法使用该用户名或邮箱注册。") from exc
    return apply_pair(response, settings, pair)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthResponse:
    context = security_context(request)
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request, "login", context.ip_prefix or "unknown", settings.RATE_LIMIT_LOGIN_PER_MINUTE, 60
    )
    pair = await AuthService(AuthRepository(session), settings).login(
        payload.identifier, payload.password, context
    )
    return apply_pair(response, settings, pair)


@router.post("/refresh", response_model=AuthResponse)
async def refresh(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> AuthResponse:
    if not refresh_token:
        raise APIError(401, "invalid_refresh_token", "会话已失效，请重新登录。")
    settings: Settings = request.app.state.settings
    try:
        pair = await AuthService(AuthRepository(session), settings).rotate(
            refresh_token, security_context(request)
        )
    except RefreshReplayDetected:
        await session.commit()
        clear_auth_cookies(response, settings)
        raise
    return apply_pair(response, settings, pair)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> None:
    settings: Settings = request.app.state.settings
    if refresh_token:
        repository = AuthRepository(session)
        current = await repository.get_session_by_hash(
            hash_refresh_token(settings, refresh_token), for_update=True
        )
        if current is not None and current.revoked_at is None:
            current.revoked_at = datetime.now(timezone.utc)
            await repository.add_audit("logout", "success", user_id=current.user_id)
    clear_auth_cookies(response, settings)


@router.post("/logout-all", status_code=204)
async def logout_all(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[User, Depends(get_current_user)],
) -> None:
    repository = AuthRepository(session)
    await repository.revoke_all(user.id, datetime.now(timezone.utc))
    await repository.add_audit("logout_all", "success", user_id=user.id)
    clear_auth_cookies(response, request.app.state.settings)


@router.get("/me", response_model=UserResponse)
async def me(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserResponse:
    configured = bool(await session.scalar(select(exists().where(
        UserApiCredential.user_id == user.id,
        UserApiCredential.deleted_at.is_(None),
        UserApiCredential.is_enabled.is_(True),
    ))))
    return user_response(user, configured)
