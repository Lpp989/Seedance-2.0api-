from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import ValidationError

from app.api.credential_schemas import (
    ApiModelCreate, ApiModelResponse, ApiModelUpdate, CredentialCreate,
    CredentialResponse, CredentialUpdate, MappingImport, MappingPreview, MappingSave, MappingVerify,
)
from app.api.deps import get_current_user
from app.api.errors import APIError
from app.config import Settings
from app.core.encryption import CredentialCipher
from app.core.rate_limit import enforce_rate_limit
from app.core.safe_url import safe_connection_probe, validate_provider_url
from app.db import get_db_session
from app.db.models import ProviderMapping, SecurityAuditEvent, Task, User, UserApiCredential, UserApiModel
from app.providers.mapping_schema import DeclarativeProviderMapping
from app.providers.declarative import extract_path, render
from app.providers.redaction import redact
from app.providers.registry import PROVIDERS, provider_catalog


router = APIRouter(tags=["provider settings"])


def parse_mapping(value: dict[str, Any]) -> DeclarativeProviderMapping:
    try:
        return DeclarativeProviderMapping.model_validate(value)
    except ValidationError as exc:
        raise APIError(422, "invalid_provider_mapping", "声明式映射未通过安全 Schema 校验。") from exc


def credential_response(item: UserApiCredential) -> CredentialResponse:
    return CredentialResponse(
        id=item.id, name=item.name, provider_type=item.provider_type, base_url=item.base_url,
        extra_config=item.extra_config, is_default=item.is_default, is_enabled=item.is_enabled,
        last_test_status=item.last_test_status, last_test_message=item.last_test_message,
        last_tested_at=item.last_tested_at, created_at=item.created_at, updated_at=item.updated_at,
    )


def model_response(item: UserApiModel) -> ApiModelResponse:
    return ApiModelResponse(
        id=item.id, credential_id=item.credential_id, display_name=item.display_name,
        upstream_model=item.upstream_model, capability_overrides=item.capability_overrides,
        is_enabled=item.is_enabled,
    )


async def owned_credential(session: AsyncSession, user_id: uuid.UUID, credential_id: uuid.UUID) -> UserApiCredential:
    item = await session.scalar(select(UserApiCredential).where(
        UserApiCredential.id == credential_id, UserApiCredential.user_id == user_id,
        UserApiCredential.deleted_at.is_(None),
    ))
    if item is None:
        raise APIError(404, "credential_not_found", "API 配置不存在。")
    return item


async def normalize_url(request: Request, value: str) -> str:
    resolver = getattr(request.app.state, "provider_resolver", None)
    try:
        return await validate_provider_url(value, **({"resolver": resolver} if resolver else {}))
    except (ValueError, OSError) as exc:
        raise APIError(422, "unsafe_provider_url", "API 地址必须是可解析的公网 HTTPS 地址。") from exc


async def audit(session: AsyncSession, user_id: uuid.UUID, event_type: str, outcome: str = "success") -> None:
    session.add(SecurityAuditEvent(user_id=user_id, event_type=event_type, outcome=outcome, details={}))


@router.get("/api/providers")
async def providers(_user: Annotated[User, Depends(get_current_user)]):
    return {"providers": provider_catalog()}


@router.get("/api/settings/api-credentials", response_model=list[CredentialResponse])
async def list_credentials(user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    items = list(await session.scalars(select(UserApiCredential).where(
        UserApiCredential.user_id == user.id, UserApiCredential.deleted_at.is_(None)
    ).order_by(UserApiCredential.is_default.desc(), UserApiCredential.created_at)))
    return [credential_response(item) for item in items]


@router.post("/api/settings/api-credentials", response_model=CredentialResponse, status_code=201)
async def create_credential(payload: CredentialCreate, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    if payload.provider_type not in PROVIDERS:
        raise APIError(422, "unsupported_provider", "不支持该提供商类型。")
    base_url = await normalize_url(request, payload.base_url)
    settings: Settings = request.app.state.settings
    encrypted, version = CredentialCipher.from_settings(settings).encrypt(payload.api_key.get_secret_value())
    has_any = await session.scalar(select(func.count()).select_from(UserApiCredential).where(
        UserApiCredential.user_id == user.id, UserApiCredential.deleted_at.is_(None)
    ))
    item = UserApiCredential(
        user_id=user.id, name=payload.name.strip(), provider_type=payload.provider_type,
        base_url=base_url, encrypted_api_key=encrypted, encryption_key_version=version,
        extra_config=payload.extra_config, is_default=payload.is_default or not has_any,
        is_enabled=payload.is_enabled,
    )
    if item.is_default:
        await session.execute(update(UserApiCredential).where(UserApiCredential.user_id == user.id).values(is_default=False))
    session.add(item)
    await audit(session, user.id, "credential_created")
    try:
        await session.flush()
    except IntegrityError as exc:
        raise APIError(409, "credential_conflict", "API 配置名称或默认项冲突。") from exc
    await session.refresh(item)
    return credential_response(item)


@router.put("/api/settings/api-credentials/{credential_id}", response_model=CredentialResponse)
async def update_credential(credential_id: uuid.UUID, payload: CredentialUpdate, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    item = await owned_credential(session, user.id, credential_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"api_key", "base_url"})
    if payload.provider_type is not None and payload.provider_type not in PROVIDERS:
        raise APIError(422, "unsupported_provider", "不支持该提供商类型。")
    if payload.base_url is not None:
        item.base_url = await normalize_url(request, payload.base_url)
    if payload.api_key is not None:
        item.encrypted_api_key, item.encryption_key_version = CredentialCipher.from_settings(request.app.state.settings).encrypt(payload.api_key.get_secret_value())
    if changes.pop("is_default", False):
        await session.execute(update(UserApiCredential).where(
            UserApiCredential.user_id == user.id, UserApiCredential.id != item.id
        ).values(is_default=False))
        item.is_default = True
    for key, value in changes.items():
        setattr(item, key, value.strip() if key == "name" else value)
    await audit(session, user.id, "credential_updated")
    try:
        await session.flush()
    except IntegrityError as exc:
        raise APIError(409, "credential_conflict", "API 配置名称或默认项冲突。") from exc
    await session.refresh(item)
    return credential_response(item)


@router.delete("/api/settings/api-credentials/{credential_id}")
async def delete_credential(credential_id: uuid.UUID, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    item = await owned_credential(session, user.id, credential_id)
    active_task = await session.scalar(select(Task.id).where(
        Task.user_id == user.id, Task.credential_id == item.id,
        Task.status.in_(("submitting", "queued", "running", "finalizing")),
    ).limit(1))
    if active_task is not None:
        raise APIError(409, "credential_in_use", "该配置仍被运行中任务使用，只能先禁用。")
    was_default = item.is_default
    item.deleted_at = datetime.now(timezone.utc)
    item.is_default = False
    item.is_enabled = False
    if was_default:
        replacement = await session.scalar(select(UserApiCredential).where(
            UserApiCredential.user_id == user.id, UserApiCredential.id != item.id,
            UserApiCredential.deleted_at.is_(None), UserApiCredential.is_enabled.is_(True),
        ).order_by(UserApiCredential.created_at).limit(1))
        if replacement:
            replacement.is_default = True
    await audit(session, user.id, "credential_deleted")
    return {"success": True}


@router.post("/api/settings/api-credentials/{credential_id}/test")
async def test_credential(credential_id: uuid.UUID, request: Request, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    await enforce_rate_limit(
        request,
        "credential_test",
        str(user.id),
        request.app.state.settings.RATE_LIMIT_CREDENTIAL_TEST_PER_MINUTE,
        60,
    )
    item = await owned_credential(session, user.id, credential_id)
    cipher = CredentialCipher.from_settings(request.app.state.settings)
    api_key = cipher.decrypt(item.encrypted_api_key, item.encryption_key_version)
    probe = getattr(request.app.state, "provider_probe", safe_connection_probe)
    try:
        ok, message = await probe(item.base_url, api_key)
    except Exception:
        ok, message = False, "连接测试失败；请检查地址、网络和凭据。"
    finally:
        api_key = ""
    item.last_test_status = "success" if ok else "failed"
    item.last_test_message = message[:200]
    item.last_tested_at = datetime.now(timezone.utc)
    await audit(session, user.id, "credential_tested", item.last_test_status)
    return {"success": ok, "status": item.last_test_status, "message": item.last_test_message}


@router.get("/api/settings/api-credentials/{credential_id}/models", response_model=list[ApiModelResponse])
async def list_models(credential_id: uuid.UUID, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    await owned_credential(session, user.id, credential_id)
    return [model_response(item) for item in await session.scalars(select(UserApiModel).where(UserApiModel.credential_id == credential_id).order_by(UserApiModel.created_at))]


@router.post("/api/settings/api-credentials/{credential_id}/models", response_model=ApiModelResponse, status_code=201)
async def create_model(credential_id: uuid.UUID, payload: ApiModelCreate, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    await owned_credential(session, user.id, credential_id)
    item = UserApiModel(credential_id=credential_id, **payload.model_dump())
    session.add(item)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise APIError(409, "model_conflict", "该上游模型已存在。") from exc
    return model_response(item)


@router.put("/api/settings/api-models/{model_id}", response_model=ApiModelResponse)
async def update_model(model_id: uuid.UUID, payload: ApiModelUpdate, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    item = await session.scalar(select(UserApiModel).join(UserApiCredential).where(
        UserApiModel.id == model_id, UserApiCredential.user_id == user.id,
        UserApiCredential.deleted_at.is_(None),
    ))
    if item is None:
        raise APIError(404, "model_not_found", "模型不存在。")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    await session.flush()
    await session.refresh(item)
    return model_response(item)


@router.delete("/api/settings/api-models/{model_id}")
async def delete_model(model_id: uuid.UUID, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    item = await session.scalar(select(UserApiModel).join(UserApiCredential).where(
        UserApiModel.id == model_id, UserApiCredential.user_id == user.id,
        UserApiCredential.deleted_at.is_(None),
    ))
    if item is None:
        raise APIError(404, "model_not_found", "模型不存在。")
    await session.delete(item)
    return {"success": True}


@router.post("/api/provider-mappings/validate")
async def validate_mapping(mapping: dict[str, Any], _user: Annotated[User, Depends(get_current_user)]):
    parsed = parse_mapping(mapping)
    return {"valid": True, "schema_version": parsed.schema_version}


@router.post("/api/provider-mappings/test")
async def preview_mapping(payload: MappingPreview, _user: Annotated[User, Depends(get_current_user)]):
    parsed = parse_mapping(payload.mapping)
    return {
        "mode": "preview_only", "created_task": False,
        "request": redact({
            "method": parsed.create.method,
            "path": render(parsed.create.path, payload.variables),
            "body": render(parsed.create.body, payload.variables),
        }),
        "message": "仅生成脱敏请求预览；未访问上游、未创建收费任务。",
    }


@router.post("/api/provider-mappings/import")
async def import_mapping(payload: MappingImport, _user: Annotated[User, Depends(get_current_user)]):
    document = payload.document
    if payload.source_type == "openapi":
        raw_paths = document.get("paths")
        paths: dict[str, Any] = raw_paths if isinstance(raw_paths, dict) else {}
        create_path = next((path for path, methods in paths.items() if isinstance(methods, dict) and "post" in methods), "/tasks")
        query_path = next((path for path, methods in paths.items() if isinstance(methods, dict) and "get" in methods and "{" in path), "/tasks/{{upstream_task_id}}")
    else:
        create_path = str(document.get("create_path") or "/tasks")
        query_path = str(document.get("query_path") or "/tasks/{{upstream_task_id}}")
    create_path = create_path.replace("{id}", "{{upstream_task_id}}")
    query_path = query_path.replace("{id}", "{{upstream_task_id}}")
    draft = {
        "schema_version": "1.0", "auth": {"kind": "bearer"},
        "create": {"method": "POST", "path": create_path, "body": {"prompt": "{{prompt}}", "model": "{{model}}"}, "max_retries": 0},
        "query": {"method": "GET", "path": query_path, "max_retries": 2},
        "response": {"task_id_path": "data.id", "status_path": "data.status", "result_url_path": "data.result_url"},
    }
    parse_mapping(draft)
    return {"mapping": draft, "validation_status": "draft", "requires_user_confirmation": True, "warnings": ["字段路径为保守草稿，必须校验并用脱敏样例完成流程验证。"]}


@router.put("/api/provider-mappings/{mapping_id}")
async def save_mapping(mapping_id: uuid.UUID, payload: MappingSave, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    parsed = parse_mapping(payload.mapping)
    existing = await session.scalar(select(ProviderMapping).where(ProviderMapping.id == mapping_id))
    if existing is not None and existing.user_id != user.id:
        raise APIError(404, "mapping_not_found", "映射不存在。")
    previous = existing
    if previous is not None and previous.protocol_key != payload.protocol_key:
        raise APIError(409, "mapping_protocol_immutable", "映射协议标识不可原地更改。")
    latest = await session.scalar(select(func.max(ProviderMapping.version)).where(
        ProviderMapping.user_id == user.id, ProviderMapping.protocol_key == payload.protocol_key
    ))
    item = ProviderMapping(
        user_id=user.id, name=payload.name, protocol_key=payload.protocol_key,
        version=(latest or 0) + 1, mapping_schema_version=parsed.schema_version,
        mapping=parsed.model_dump(mode="json"), source_type=payload.source_type,
        validation_status="schema_valid", is_enabled=False,
    )
    session.add(item)
    await session.flush()
    return {"id": str(item.id), "version": item.version, "validation_status": item.validation_status}


@router.post("/api/provider-mappings/{mapping_id}/verify")
async def verify_mapping(mapping_id: uuid.UUID, payload: MappingVerify, user: Annotated[User, Depends(get_current_user)], session: Annotated[AsyncSession, Depends(get_db_session)]):
    if not payload.confirmed_by_user:
        raise APIError(409, "mapping_confirmation_required", "必须由用户确认映射和脱敏样例。")
    item = await session.scalar(select(ProviderMapping).where(ProviderMapping.id == mapping_id, ProviderMapping.user_id == user.id))
    if item is None:
        raise APIError(404, "mapping_not_found", "映射不存在。")
    parsed = parse_mapping(item.mapping)
    observed = set()
    for sample in payload.samples:
        extract_path(sample, parsed.response.task_id_path)
        raw_status = str(extract_path(sample, parsed.response.status_path)).casefold()
        for group, values in parsed.statuses.model_dump().items():
            if raw_status in {str(value).casefold() for value in values}:
                observed.add(group)
    if not {"running", "succeeded", "failed"}.issubset(observed):
        raise APIError(422, "mapping_flow_incomplete", "样例必须覆盖 running、succeeded 和 failed。")
    item.validation_status = "flow_verified"
    item.is_enabled = True
    await session.flush()
    return {"id": str(item.id), "validation_status": item.validation_status, "is_enabled": True, "network_called": False}
