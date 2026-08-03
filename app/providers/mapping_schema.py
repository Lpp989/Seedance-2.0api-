from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SAFE_PLACEHOLDERS = {
    "api_key", "prompt", "model", "duration", "ratio", "resolution",
    "upstream_task_id", "first_frame_url", "last_frame_url",
}
PLACEHOLDER = re.compile(r"\{\{([a-z_][a-z0-9_]*)\}\}")
FIELD_PATH = re.compile(r"^(?:\$\.)?[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthMapping(StrictModel):
    kind: Literal["bearer", "header"]
    header_name: str = Field(default="Authorization", min_length=1, max_length=80)
    value_template: str = Field(default="Bearer {{api_key}}", max_length=200)

    @field_validator("value_template")
    @classmethod
    def only_api_key(cls, value: str) -> str:
        if set(PLACEHOLDER.findall(value)) != {"api_key"}:
            raise ValueError("auth template must contain only {{api_key}}")
        return value


class RequestMapping(StrictModel):
    method: Literal["GET", "POST", "PUT", "DELETE"]
    path: str = Field(min_length=1, max_length=300, pattern=r"^/")
    body: dict[str, Any] = Field(default_factory=dict)
    body_mode: Literal["json", "form", "multipart"] = "json"
    timeout_seconds: Annotated[float, Field(ge=1, le=30)] = 10
    max_retries: Annotated[int, Field(ge=0, le=3)] = 1


class ResponseMapping(StrictModel):
    task_id_path: str = Field(min_length=1, max_length=200)
    status_path: str = Field(min_length=1, max_length=200)
    result_url_path: str | None = Field(default=None, max_length=200)
    error_path: str | None = Field(default=None, max_length=200)

    @field_validator("task_id_path", "status_path", "result_url_path", "error_path")
    @classmethod
    def field_paths_only(cls, value: str | None) -> str | None:
        if value is not None and not FIELD_PATH.fullmatch(value):
            raise ValueError("response paths must be simple dotted field paths")
        return value


class StatusMapping(StrictModel):
    queued: list[str] = Field(default_factory=lambda: ["queued"])
    running: list[str] = Field(default_factory=lambda: ["running", "processing"])
    succeeded: list[str] = Field(default_factory=lambda: ["succeeded", "completed"])
    failed: list[str] = Field(default_factory=lambda: ["failed", "error", "cancelled"])


class DeclarativeProviderMapping(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    auth: AuthMapping
    create: RequestMapping
    query: RequestMapping
    cancel: RequestMapping | None = None
    response: ResponseMapping
    statuses: StatusMapping = Field(default_factory=StatusMapping)
    verify_tls: Literal[True] = True

    @model_validator(mode="after")
    def validate_declarative_content(self) -> "DeclarativeProviderMapping":
        serialized = json.dumps(self.model_dump(), ensure_ascii=False).casefold()
        forbidden = ("${", "{{env", "__", "javascript:", "eval(", "exec(", "<script")
        if any(marker in serialized for marker in forbidden):
            raise ValueError("mapping contains executable or environment-dependent content")
        placeholders = set(PLACEHOLDER.findall(serialized))
        if not placeholders.issubset(SAFE_PLACEHOLDERS):
            raise ValueError("mapping contains unsupported placeholders")
        for request_mapping in (self.create, self.query, self.cancel):
            if request_mapping is None:
                continue
            for key in request_mapping.body:
                normalized = key.casefold().replace("-", "_")
                if any(marker in normalized for marker in ("api_key", "secret", "access_token", "password", "cookie", "authorization")):
                    raise ValueError("mapping bodies cannot persist credential fields")
        return self
