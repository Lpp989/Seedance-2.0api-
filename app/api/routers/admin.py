from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.errors import APIError
from app.db import get_db_session
from app.db.models import MediaLibraryItem, SecurityAuditEvent, Task, User, UserSession


router = APIRouter(prefix="/api/admin", tags=["admin"])


class AdminUserAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["disable", "restore", "delete"]
    confirmed: bool


def serialize_user(user: User, task_count: int = 0, media_count: int = 0) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "is_active": user.is_active,
        "is_admin": user.is_admin,
        "deleted_at": user.deleted_at.isoformat() if user.deleted_at else None,
        "created_at": user.created_at.isoformat(),
        "task_count": task_count,
        "media_count": media_count,
    }


async def active_admin_count(session: AsyncSession) -> int:
    # Lock all currently active administrators so two concurrent requests
    # cannot both conclude that another administrator remains.
    locked_ids = list(
        await session.scalars(
            select(User.id)
            .where(User.is_admin.is_(True), User.is_active.is_(True), User.deleted_at.is_(None))
            .with_for_update()
        )
    )
    return len(locked_ids)


async def target_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise APIError(404, "admin_user_not_found", "用户不存在。")
    return user


@router.get("/stats")
async def admin_stats(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    users = await session.execute(
        select(
            func.count(User.id),
            func.count(User.id).filter(User.is_active.is_(True), User.deleted_at.is_(None)),
            func.count(User.id).filter(User.deleted_at.is_not(None)),
        )
    )
    total_users, active_users, deleted_users = users.one()
    tasks = await session.execute(
        select(
            func.count(Task.id),
            func.count(Task.id).filter(Task.status.in_(("submitting", "queued", "running", "finalizing"))),
            func.count(Task.id).filter(Task.status == "succeeded"),
        )
    )
    total_tasks, active_tasks, succeeded_tasks = tasks.one()
    media_count = int(await session.scalar(select(func.count(MediaLibraryItem.id)).where(MediaLibraryItem.deleted_at.is_(None))) or 0)
    return {
        "users": {"total": int(total_users), "active": int(active_users), "deleted": int(deleted_users)},
        "tasks": {"total": int(total_tasks), "active": int(active_tasks), "succeeded": int(succeeded_tasks)},
        "media": {"active": media_count},
    }


@router.get("/users")
async def list_admin_users(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    statement = select(User)
    term = q.strip().casefold()
    if term:
        escaped = term.replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        statement = statement.where(
            or_(User.username_normalized.ilike(pattern, escape="\\"), User.email_normalized.ilike(pattern, escape="\\"))
        )
    total = int(await session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    users = list(await session.scalars(statement.order_by(User.created_at.desc()).limit(limit).offset(offset)))
    ids = [user.id for user in users]
    task_counts: dict[uuid.UUID, int] = {}
    media_counts: dict[uuid.UUID, int] = {}
    if ids:
        task_counts = {key: int(value) for key, value in await session.execute(
            select(Task.user_id, func.count(Task.id)).where(Task.user_id.in_(ids)).group_by(Task.user_id)
        )}
        media_counts = {key: int(value) for key, value in await session.execute(
            select(MediaLibraryItem.user_id, func.count(MediaLibraryItem.id))
            .where(MediaLibraryItem.user_id.in_(ids), MediaLibraryItem.deleted_at.is_(None))
            .group_by(MediaLibraryItem.user_id)
        )}
    return {
        "users": [serialize_user(user, task_counts.get(user.id, 0), media_counts.get(user.id, 0)) for user in users],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/users/{user_id}/action")
async def act_on_user(
    user_id: uuid.UUID,
    payload: AdminUserAction,
    request: Request,
    admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    if not payload.confirmed:
        raise APIError(409, "admin_confirmation_required", "管理员危险操作必须二次确认。")
    target = await target_user(session, user_id)
    if target.id == admin.id and payload.action in {"disable", "delete"}:
        raise APIError(409, "admin_self_action_forbidden", "管理员不能禁用或删除自己的账号。")
    if payload.action in {"disable", "delete"} and target.is_admin and target.is_active and target.deleted_at is None:
        if await active_admin_count(session) <= 1:
            raise APIError(409, "last_admin_required", "不能禁用或删除最后一个可用管理员。")

    now = datetime.now(timezone.utc)
    if payload.action == "disable":
        if target.deleted_at is not None:
            raise APIError(409, "deleted_user_requires_restore", "已删除用户必须先恢复。")
        target.is_active = False
    elif payload.action == "restore":
        target.deleted_at = None
        target.is_active = True
    else:
        target.deleted_at = now
        target.is_active = False

    if payload.action in {"disable", "delete"}:
        await session.execute(
            update(UserSession)
            .where(UserSession.user_id == target.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    session.add(
        SecurityAuditEvent(
            user_id=admin.id,
            event_type=f"admin_user_{payload.action}",
            outcome="success",
            request_id=getattr(request.state, "request_id", None),
            details={"actor_id": str(admin.id), "target_user_id": str(target.id), "action": payload.action},
        )
    )
    await session.flush()
    return {"success": True, "user": serialize_user(target)}


@router.get("/audit-events")
async def admin_audit_events(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    events = list(
        await session.scalars(
            select(SecurityAuditEvent)
            .where(SecurityAuditEvent.event_type.like("admin_user_%"))
            .order_by(SecurityAuditEvent.created_at.desc())
            .limit(limit)
        )
    )
    return {
        "events": [
            {
                "id": str(event.id),
                "event_type": event.event_type,
                "outcome": event.outcome,
                "actor_id": str(event.user_id) if event.user_id else None,
                "details": event.details,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]
    }
