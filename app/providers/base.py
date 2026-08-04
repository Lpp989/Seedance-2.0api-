from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProviderStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    UNKNOWN = "unknown"


class UnifiedVideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    prompt: str = Field(default="", max_length=4000)
    duration: int = Field(ge=1, le=60)
    ratio: str
    resolution: str
    generate_audio: bool = True
    watermark: bool = True
    first_frame_url: str | None = None
    last_frame_url: str | None = None
    references: list[dict[str, str]] = Field(default_factory=list, max_length=10)


class ProviderTask(BaseModel):
    upstream_task_id: str
    status: ProviderStatus
    result_url: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: dict[str, Any] = Field(default_factory=dict)
    request_redacted: dict[str, Any] = Field(default_factory=dict)
    response_redacted: dict[str, Any] = Field(default_factory=dict)


class ProviderHealth(BaseModel):
    ok: bool
    message: str


class ProviderCapabilities(BaseModel):
    inputs: set[str]
    resolutions: set[str]
    ratios: set[str]
    min_duration: int
    max_duration: int
    supports_audio: bool
    supports_cancel: bool


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, code: str = "provider_error", submission_unknown: bool = False):
        super().__init__(message)
        self.code = code
        self.submission_unknown = submission_unknown


class VideoProvider(ABC):
    capabilities: ProviderCapabilities

    @abstractmethod
    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask: ...

    @abstractmethod
    async def query_task(self, upstream_task_id: str) -> ProviderTask: ...

    @abstractmethod
    async def cancel_task(self, upstream_task_id: str) -> None: ...

    @abstractmethod
    async def download_result(self, url: str) -> bytes: ...

    async def close(self) -> None:
        return None

    def validate_request(self, request: UnifiedVideoRequest) -> None:
        unsupported = {item.get("type", "") for item in request.references} - self.capabilities.inputs
        if unsupported or request.resolution not in self.capabilities.resolutions or request.ratio not in self.capabilities.ratios:
            raise ProviderError("当前提供商不支持所选输入或参数组合", code="unsupported_capability")
        if not self.capabilities.min_duration <= request.duration <= self.capabilities.max_duration:
            raise ProviderError("当前提供商不支持所选时长", code="unsupported_capability")
        if request.generate_audio and not self.capabilities.supports_audio:
            raise ProviderError("当前提供商不支持音频生成", code="unsupported_capability")
