from __future__ import annotations

import hashlib
import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.errors import APIError
from app.core.encryption import CredentialCipher
from app.core.rate_limit import enforce_rate_limit
from app.db import get_db_session
from app.db.models import MediaLibraryItem, ProviderMapping, Task, User, UserApiCredential, UserApiModel
from app.providers.base import ProviderError, ProviderStatus, UnifiedVideoRequest
from app.providers.registry import provider_context
from app.providers.registry import PROVIDER_CLASSES
from app.oss_client import get_api_url


router = APIRouter(tags=["tasks"])
TERMINAL = {"succeeded", "failed", "canceled", "cancelled", "submission_unknown"}


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credential_id: uuid.UUID
    model_id: uuid.UUID
    submission_key: str = Field(min_length=1, max_length=128)
    confirmed: bool
    prompt: str = Field(default="", max_length=4000)
    duration: int = Field(default=5, ge=1, le=60)
    ratio: str = "16:9"
    resolution: str = "720p"
    generate_audio: bool = True
    watermark: bool = True
    conversation_id: uuid.UUID | None = None
    first_frame_path: str | None = None
    last_frame_path: str | None = None
    references: list[dict[str, str]] = Field(default_factory=list, max_length=10)


def task_data(task: Task) -> dict[str, Any]:
    return {
        "id": str(task.id), "status": task.status, "prompt": task.prompt,
        "credential_id": str(task.credential_id) if task.credential_id else None,
        "provider_type": task.provider_type, "model": task.upstream_model or task.model,
        "upstream_task_id": task.upstream_task_id, "video_url": task.video_url,
        "error_message": task.error_message, "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
    }


async def owned_task(session: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> Task:
    task = await session.scalar(select(Task).where(Task.id == task_id, Task.user_id == user_id))
    if task is None:
        raise APIError(404, "task_not_found", "任务不存在。")
    return task


async def task_dependencies(session: AsyncSession, user_id: uuid.UUID, payload: TaskCreateRequest):
    credential = await session.scalar(select(UserApiCredential).where(
        UserApiCredential.id == payload.credential_id, UserApiCredential.user_id == user_id,
        UserApiCredential.deleted_at.is_(None), UserApiCredential.is_enabled.is_(True),
    ))
    if credential is None:
        raise APIError(404, "credential_not_found", "API 配置不存在或已禁用。")
    model = await session.scalar(select(UserApiModel).where(
        UserApiModel.id == payload.model_id, UserApiModel.credential_id == credential.id,
        UserApiModel.is_enabled.is_(True),
    ))
    if model is None:
        raise APIError(404, "model_not_found", "模型不存在或不属于所选 API 配置。")
    mapping = None
    if credential.provider_type == "custom_rest":
        try:
            mapping_id = uuid.UUID(str(credential.extra_config.get("mapping_id")))
        except (ValueError, TypeError) as exc:
            raise APIError(422, "mapping_not_verified", "请选择已完成流程验证的映射。") from exc
        mapping = await session.scalar(select(ProviderMapping).where(
            ProviderMapping.id == mapping_id, ProviderMapping.user_id == user_id,
            ProviderMapping.validation_status == "flow_verified", ProviderMapping.is_enabled.is_(True),
        ))
        if mapping is None:
            raise APIError(422, "mapping_not_verified", "AI/导入映射必须经用户确认和完整流程验证后才能创建任务。")
    return credential, model, mapping


@router.post("/api/create_task", status_code=201)
async def create_task(payload: TaskCreateRequest, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    await enforce_rate_limit(
        request,
        "create_task",
        str(user.id),
        request.app.state.settings.RATE_LIMIT_CREATE_TASK_PER_MINUTE,
        60,
    )
    if not payload.confirmed:
        raise APIError(409, "billing_confirmation_required", "创建上游视频任务可能产生费用，请先明确确认。")
    credential, model, mapping = await task_dependencies(session, user.id, payload)
    fingerprint_source = {**payload.model_dump(mode="json"), "user_id": str(user.id), "credential_id": str(credential.id)}
    fingerprint = hashlib.sha256(json.dumps(fingerprint_source, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    existing = await session.scalar(select(Task).where(Task.user_id == user.id, Task.submission_key == payload.submission_key))
    if existing:
        if existing.request_fingerprint != fingerprint:
            raise APIError(409, "submission_key_conflict", "submission_key 已用于不同请求。")
        return {"duplicate": True, "task": task_data(existing)}
    referenced_paths = [path for path in (payload.first_frame_path, payload.last_frame_path) if path]
    referenced_paths.extend(item.get("storage_path", "") for item in payload.references)
    owned_paths: dict[str, MediaLibraryItem] = {}
    if referenced_paths:
        owned_items = list(await session.scalars(select(MediaLibraryItem).where(
            MediaLibraryItem.user_id == user.id,
            MediaLibraryItem.storage_path.in_(referenced_paths),
            MediaLibraryItem.deleted_at.is_(None),
        )))
        owned_paths = {item.storage_path: item for item in owned_items}
        if any(path not in owned_paths for path in referenced_paths):
            raise APIError(404, "media_not_found", "引用媒体不存在。")
    first_frame_url = await get_api_url(owned_paths[payload.first_frame_path].storage_path, "image") if payload.first_frame_path else None
    last_frame_url = await get_api_url(owned_paths[payload.last_frame_path].storage_path, "image") if payload.last_frame_path else None
    references = []
    for item in payload.references:
        media_type = item.get("type", "")
        path = owned_paths[item.get("storage_path", "")].storage_path
        references.append({"type": media_type, "url": await get_api_url(path, media_type.replace("reference_", ""))})
    unified = UnifiedVideoRequest(
        model=model.upstream_model, prompt=payload.prompt, duration=payload.duration,
        ratio=payload.ratio, resolution=payload.resolution, generate_audio=payload.generate_audio,
        watermark=payload.watermark, first_frame_url=first_frame_url,
        last_frame_url=last_frame_url, references=references,
    )
    task = Task(
        user_id=user.id, model=model.upstream_model, upstream_model=model.upstream_model,
        prompt=payload.prompt, duration=payload.duration, ratio=payload.ratio,
        resolution=payload.resolution, generate_audio=payload.generate_audio,
        watermark=payload.watermark, conversation_id=payload.conversation_id,
        credential_id=credential.id, provider_type=credential.provider_type,
        provider_snapshot={"provider_type": credential.provider_type, "model": model.upstream_model},
        mapping_id=mapping.id if mapping else None, mapping_version=mapping.version if mapping else None,
        submission_key=payload.submission_key, request_fingerprint=fingerprint, status="submitting",
    )
    session.add(task)
    await session.flush()
    cipher = CredentialCipher.from_settings(request.app.state.settings)
    overrides = getattr(request.app.state, "provider_overrides", None)
    try:
        async with provider_context(
            credential, cipher, mapping=mapping.mapping if mapping else None,
            upstream_model=model.upstream_model, provider_overrides=overrides,
        ) as provider:
            provider.validate_request(unified)
            result = await provider.create_task(unified)
    except ProviderError as exc:
        task.status = "submission_unknown" if exc.submission_unknown else "failed"
        task.error_message = str(exc)
        await session.flush()
        await session.refresh(task)
        if exc.submission_unknown:
            return {"duplicate": False, "task": task_data(task)}
        raise APIError(422 if exc.code == "unsupported_capability" else 502, exc.code, str(exc)) from exc
    task.upstream_task_id = result.upstream_task_id
    task.status = result.status.value
    task.request_payload_redacted = result.request_redacted
    task.response_payload_redacted = result.response_redacted
    await session.flush()
    await session.refresh(task)
    return {"duplicate": False, "task": task_data(task)}


@router.get("/api/task-options")
async def task_options(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    rows = await session.execute(
        select(UserApiCredential, UserApiModel)
        .join(UserApiModel, UserApiModel.credential_id == UserApiCredential.id)
        .where(
            UserApiCredential.user_id == user.id, UserApiCredential.deleted_at.is_(None),
            UserApiCredential.is_enabled.is_(True), UserApiModel.is_enabled.is_(True),
        )
        .order_by(UserApiCredential.is_default.desc(), UserApiCredential.created_at, UserApiModel.created_at)
    )
    options = []
    for credential, model in rows:
        provider_class = PROVIDER_CLASSES.get(credential.provider_type)
        capabilities = provider_class.capabilities.model_dump(mode="json") if provider_class else {}
        options.append({
            "key": str(model.id), "model_id": str(model.id), "credential_id": str(credential.id),
            "name": f"{credential.name} · {model.display_name}", "provider_type": credential.provider_type,
            "upstream_model": model.upstream_model, "available": True, "capabilities": capabilities,
            "supports": capabilities.get("inputs", []), "resolutions": capabilities.get("resolutions", []),
            "ratios": capabilities.get("ratios", []), "durations": list(range(capabilities.get("min_duration", 1), capabilities.get("max_duration", 1) + 1)),
            "has_audio": capabilities.get("supports_audio", False),
        })
    return {"options": options}


@router.get("/api/tasks")
async def list_tasks(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)], limit: int = 20):
    tasks = list(await session.scalars(select(Task).where(Task.user_id == user.id).order_by(Task.created_at.desc()).limit(min(max(limit, 1), 100))))
    return {"tasks": [task_data(task) for task in tasks]}


@router.get("/api/check_status/{task_id}")
async def check_status(task_id: uuid.UUID, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    task = await owned_task(session, user.id, task_id)
    if task.status in TERMINAL or not task.upstream_task_id:
        return task_data(task)
    credential = await session.scalar(select(UserApiCredential).where(UserApiCredential.id == task.credential_id, UserApiCredential.user_id == user.id))
    if credential is None:
        raise APIError(409, "task_credential_unavailable", "任务原 API 配置不可用。")
    mapping = await session.scalar(select(ProviderMapping).where(ProviderMapping.id == task.mapping_id)) if task.mapping_id else None
    async with provider_context(
        credential, CredentialCipher.from_settings(request.app.state.settings),
        mapping=mapping.mapping if mapping else None, upstream_model=task.upstream_model,
        provider_overrides=getattr(request.app.state, "provider_overrides", None),
    ) as provider:
        result = await provider.query_task(task.upstream_task_id)
    task.status = "finalizing" if result.status == ProviderStatus.SUCCEEDED else result.status.value
    task.error_message = result.error_message
    task.response_payload_redacted = result.response_redacted
    await session.flush()
    await session.refresh(task)
    return task_data(task)


@router.delete("/api/tasks/{task_id}")
async def cancel_task(task_id: uuid.UUID, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    task = await owned_task(session, user.id, task_id)
    if task.status in TERMINAL:
        return {"success": True, "task": task_data(task)}
    credential = await session.scalar(select(UserApiCredential).where(UserApiCredential.id == task.credential_id, UserApiCredential.user_id == user.id))
    if credential and task.upstream_task_id:
        mapping = await session.scalar(select(ProviderMapping).where(ProviderMapping.id == task.mapping_id)) if task.mapping_id else None
        try:
            async with provider_context(credential, CredentialCipher.from_settings(request.app.state.settings), mapping=mapping.mapping if mapping else None, upstream_model=task.upstream_model, provider_overrides=getattr(request.app.state, "provider_overrides", None)) as provider:
                await provider.cancel_task(task.upstream_task_id)
        except ProviderError as exc:
            if exc.code != "cancel_unsupported":
                raise APIError(502, exc.code, str(exc)) from exc
    task.status = "canceled"
    await session.flush()
    await session.refresh(task)
    return {"success": True, "task": task_data(task)}


@router.get("/api/video/{task_id}")
async def video(task_id: uuid.UUID, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    task = await owned_task(session, user.id, task_id)
    if task.status != "succeeded" or not task.video_url:
        raise APIError(409, "video_not_ready", "视频尚未完成安全转存。")
    return {"video_url": task.video_url}
