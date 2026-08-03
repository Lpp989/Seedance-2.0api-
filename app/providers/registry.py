from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from collections.abc import AsyncIterator
from typing import Any

from app.core.encryption import CredentialCipher
from app.providers.base import VideoProvider
from app.providers.declarative import DeclarativeRESTProvider
from app.providers.microflow import CompatibleProvider, MicroflowProvider


@dataclass(frozen=True)
class ProviderDefinition:
    key: str
    name: str
    category: str
    description: str
    supports_custom_base_url: bool
    fields: tuple[str, ...]
    capabilities: tuple[str, ...]
    connection_test: str = "metadata_only"


PROVIDERS = {
    item.key: item
    for item in (
        ProviderDefinition(
            "microflow", "Microflow / Seedance", "builtin",
            "平台维护的 Microflow 兼容适配器。", True, ("base_url", "api_key"),
            ("text", "first_frame", "last_frame", "reference_image", "reference_video", "reference_audio", "cancel"),
        ),
        ProviderDefinition(
            "openai_compatible", "兼容协议", "compatible",
            "适用于平台明确支持的兼容 REST/JSON 协议。", True, ("base_url", "api_key"),
            ("text", "image", "poll", "cancel"),
        ),
        ProviderDefinition(
            "custom_rest", "自定义 REST", "declarative",
            "仅支持声明式常规 HTTPS REST/JSON；不执行用户代码，不支持 OAuth、复杂签名、SSE/WebSocket 或分片上传。",
            True, ("base_url", "api_key", "mapping_id"), ("declarative", "poll"),
        ),
    )
}


def provider_catalog() -> list[dict]:
    return [asdict(provider) for provider in PROVIDERS.values()]


PROVIDER_CLASSES: dict[str, type[VideoProvider]] = {
    "microflow": MicroflowProvider,
    "openai_compatible": CompatibleProvider,
    "custom_rest": DeclarativeRESTProvider,
}


@asynccontextmanager
async def provider_context(
    credential: Any,
    cipher: CredentialCipher,
    *,
    mapping: dict | None = None,
    upstream_model: str | None = None,
    provider_overrides: dict[str, type[VideoProvider]] | None = None,
) -> AsyncIterator[VideoProvider]:
    classes = {**PROVIDER_CLASSES, **(provider_overrides or {})}
    provider_class = classes.get(credential.provider_type)
    if provider_class is None:
        raise ValueError("unsupported provider type")
    api_key = cipher.decrypt(credential.encrypted_api_key, credential.encryption_key_version)
    try:
        kwargs = {"base_url": credential.base_url, "api_key": api_key, "extra_config": credential.extra_config, "model": upstream_model}
        if credential.provider_type == "custom_rest":
            if mapping is None:
                raise ValueError("verified provider mapping is required")
            kwargs["mapping"] = mapping
        provider = provider_class(**kwargs)
        try:
            yield provider
        finally:
            await provider.close()
    finally:
        api_key = ""
