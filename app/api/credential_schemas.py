from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


SENSITIVE_CONFIG_KEYS = ("api_key", "secret", "token", "password", "authorization", "cookie", "credential")


def reject_secret_config(value: Any) -> Any:
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = str(key).casefold().replace("-", "_")
            if any(marker in normalized for marker in SENSITIVE_CONFIG_KEYS):
                raise ValueError("extra_config cannot contain secrets or credentials")
            reject_secret_config(nested)
    elif isinstance(value, list):
        for nested in value:
            reject_secret_config(nested)
    return value


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CredentialCreate(StrictRequest):
    name: str = Field(min_length=1, max_length=100)
    provider_type: str = Field(min_length=1, max_length=50)
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: SecretStr = Field(min_length=1, max_length=4096)
    extra_config: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False
    is_enabled: bool = True

    _safe_extra_config = field_validator("extra_config")(reject_secret_config)


class CredentialUpdate(StrictRequest):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    provider_type: str | None = Field(default=None, min_length=1, max_length=50)
    base_url: str | None = Field(default=None, min_length=1, max_length=1000)
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    extra_config: dict[str, Any] | None = None
    is_default: bool | None = None
    is_enabled: bool | None = None

    _safe_extra_config = field_validator("extra_config")(reject_secret_config)


class CredentialResponse(BaseModel):
    id: uuid.UUID
    name: str
    provider_type: str
    base_url: str
    key_configured: bool = True
    key_mask: str = "••••••••"
    extra_config: dict[str, Any]
    is_default: bool
    is_enabled: bool
    last_test_status: str | None
    last_test_message: str | None
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ApiModelCreate(StrictRequest):
    display_name: str = Field(min_length=1, max_length=100)
    upstream_model: str = Field(min_length=1, max_length=200)
    capability_overrides: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = True


class ApiModelUpdate(StrictRequest):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=200)
    capability_overrides: dict[str, Any] | None = None
    is_enabled: bool | None = None


class ApiModelResponse(BaseModel):
    id: uuid.UUID
    credential_id: uuid.UUID
    display_name: str
    upstream_model: str
    capability_overrides: dict[str, Any]
    is_enabled: bool


class MappingSave(StrictRequest):
    name: str = Field(min_length=1, max_length=100)
    protocol_key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    mapping: dict[str, Any]
    source_type: str = Field(default="manual", pattern=r"^(manual|openapi_import|ai_draft)$")


class MappingPreview(StrictRequest):
    mapping: dict[str, Any]
    variables: dict[str, Any] = Field(default_factory=dict)


class MappingImport(StrictRequest):
    source_type: str = Field(pattern=r"^(openapi|sample)$")
    document: dict[str, Any]


class MappingVerify(StrictRequest):
    confirmed_by_user: bool
    samples: list[dict[str, Any]] = Field(min_length=3, max_length=10)
