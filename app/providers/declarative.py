from __future__ import annotations

import json
from typing import Any

import httpx

from app.providers.base import ProviderCapabilities, ProviderError, ProviderStatus, ProviderTask, UnifiedVideoRequest, VideoProvider
from app.providers.mapping_schema import DeclarativeProviderMapping, RequestMapping
from app.providers.redaction import redact


MAX_RESPONSE_BYTES = 1_048_576


def extract_path(payload: dict[str, Any], path: str | None) -> Any:
    if not path:
        return None
    value: Any = payload
    for part in path.removeprefix("$.").split("."):
        if not isinstance(value, dict) or part not in value:
            raise ProviderError("上游响应缺少映射字段", code="invalid_provider_response")
        value = value[part]
    return value


def render(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: render(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [render(item, variables) for item in value]
    if isinstance(value, str):
        for key, replacement in variables.items():
            value = value.replace("{{" + key + "}}", str(replacement or ""))
    return value


class DeclarativeRESTProvider(VideoProvider):
    capabilities = ProviderCapabilities(
        inputs={"reference_image", "reference_video"}, resolutions={"480p", "720p", "1080p"},
        ratios={"16:9", "9:16", "1:1"}, min_duration=1, max_duration=60,
        supports_audio=False, supports_cancel=True,
    )

    def __init__(self, base_url: str, api_key: str, mapping: dict[str, Any], *, transport: httpx.AsyncBaseTransport | None = None, **_kwargs):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.mapping = DeclarativeProviderMapping.model_validate(mapping)
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        auth = self.mapping.auth
        return {auth.header_name: auth.value_template.replace("{{api_key}}", self.api_key), "Accept": "application/json"}

    async def _request(self, spec: RequestMapping, variables: dict[str, Any], *, allow_retry: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        path = render(spec.path, variables)
        body = render(spec.body, variables)
        attempts = spec.max_retries + 1 if allow_retry else 1
        async with httpx.AsyncClient(timeout=spec.timeout_seconds, follow_redirects=False, transport=self.transport) as client:
            for attempt in range(attempts):
                response = await client.request(
                    spec.method, self.base_url + path, headers=self._headers(),
                    json=body if spec.body_mode == "json" else None,
                    data=body if spec.body_mode == "form" else None,
                    files={key: (None, str(value)) for key, value in body.items()} if spec.body_mode == "multipart" else None,
                )
                if response.status_code in {429, 502, 503, 504} and attempt + 1 < attempts:
                    continue
                if int(response.headers.get("content-length", "0") or 0) > MAX_RESPONSE_BYTES or len(response.content) > MAX_RESPONSE_BYTES:
                    raise ProviderError("上游响应超过安全上限", code="provider_response_too_large")
                if response.status_code >= 400:
                    raise ProviderError("上游返回错误状态", code="provider_http_error")
                try:
                    payload = response.json()
                except (json.JSONDecodeError, UnicodeError) as exc:
                    raise ProviderError("上游返回无效 JSON", code="invalid_provider_response") from exc
                if not isinstance(payload, dict):
                    raise ProviderError("上游 JSON 必须是对象", code="invalid_provider_response")
                return payload, redact({"method": spec.method, "path": path, "body": body})
        raise ProviderError("上游请求失败", code="provider_http_error")

    def _task(self, raw: dict[str, Any], request_redacted: dict[str, Any] | None = None) -> ProviderTask:
        response = self.mapping.response
        upstream_id = str(extract_path(raw, response.task_id_path))
        raw_status = str(extract_path(raw, response.status_path)).casefold()
        statuses = self.mapping.statuses
        status = ProviderStatus.UNKNOWN
        for target, values in ((ProviderStatus.QUEUED, statuses.queued), (ProviderStatus.RUNNING, statuses.running), (ProviderStatus.SUCCEEDED, statuses.succeeded), (ProviderStatus.FAILED, statuses.failed)):
            if raw_status in {value.casefold() for value in values}:
                status = target
                break
        return ProviderTask(
            upstream_task_id=upstream_id, status=status,
            result_url=str(extract_path(raw, response.result_url_path)) if response.result_url_path else None,
            error_message=str(extract_path(raw, response.error_path)) if response.error_path else None,
            request_redacted=request_redacted or {}, response_redacted=redact(raw),
        )

    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask:
        self.validate_request(request)
        variables = request.model_dump()
        raw, preview = await self._request(self.mapping.create, variables, allow_retry=False)
        return self._task(raw, preview)

    async def query_task(self, upstream_task_id: str) -> ProviderTask:
        raw, preview = await self._request(self.mapping.query, {"upstream_task_id": upstream_task_id}, allow_retry=True)
        return self._task(raw, preview)

    async def cancel_task(self, upstream_task_id: str) -> None:
        if self.mapping.cancel is None:
            raise ProviderError("该映射不支持取消", code="cancel_unsupported")
        await self._request(self.mapping.cancel, {"upstream_task_id": upstream_task_id}, allow_retry=True)

    async def download_result(self, url: str) -> bytes:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, transport=self.transport) as client:
            response = await client.get(url)
            response.raise_for_status()
            if len(response.content) > MAX_RESPONSE_BYTES * 200:
                raise ProviderError("结果文件超过安全上限", code="provider_response_too_large")
            return response.content

    async def close(self) -> None:
        self.api_key = ""
