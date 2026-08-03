from __future__ import annotations

from app.providers.base import (
    ProviderCapabilities, ProviderError, ProviderStatus, ProviderTask,
    UnifiedVideoRequest, VideoProvider,
)
from app.providers.redaction import redact
from app.volcano_api import VolcanoAPIError, VolcanoGatewayError, VolcanoVideoAPI


STATUS_MAP = {
    "queued": ProviderStatus.QUEUED, "pending": ProviderStatus.QUEUED,
    "processing": ProviderStatus.RUNNING, "running": ProviderStatus.RUNNING,
    "succeeded": ProviderStatus.SUCCEEDED, "completed": ProviderStatus.SUCCEEDED,
    "failed": ProviderStatus.FAILED, "error": ProviderStatus.FAILED,
    "cancelled": ProviderStatus.CANCELED, "canceled": ProviderStatus.CANCELED,
}


class MicroflowProvider(VideoProvider):
    capabilities = ProviderCapabilities(
        inputs={"reference_image", "reference_video", "reference_audio"},
        resolutions={"480p", "720p", "1080p"},
        ratios={"16:9", "9:16", "1:1", "21:9", "4:3", "3:4"},
        min_duration=4, max_duration=15, supports_audio=True, supports_cancel=False,
    )

    def __init__(self, base_url: str, api_key: str, model: str | None = None, **_kwargs):
        self.client = VolcanoVideoAPI(base_url, api_key)
        self._model = model

    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask:
        self.validate_request(request)
        self._model = request.model
        try:
            raw = await self.client.create_video_task(
                model=request.model, prompt=request.prompt,
                first_frame_url=request.first_frame_url, last_frame_url=request.last_frame_url,
                reference_inputs=request.references, ratio=request.ratio, duration=request.duration,
                resolution=request.resolution, generate_audio=request.generate_audio,
                watermark=request.watermark, max_retries=1,
            )
        except VolcanoGatewayError as exc:
            raise ProviderError("上游提交结果未知，请勿重复提交", code="submission_unknown", submission_unknown=True) from exc
        except VolcanoAPIError as exc:
            raise ProviderError(exc.chinese_message or "上游拒绝创建任务", code=exc.error_code or "provider_rejected") from exc
        return ProviderTask(
            upstream_task_id=str(raw.get("id") or ""), status=ProviderStatus.QUEUED,
            request_redacted=redact(raw.get("api_request_raw") or {}),
            response_redacted=redact(raw.get("api_response_raw") or {}),
        )

    async def query_task(self, upstream_task_id: str) -> ProviderTask:
        try:
            raw = await self.client.query_task(upstream_task_id, model=self._model or "configured-model")
        except Exception as exc:
            raise ProviderError("查询上游任务失败", code="provider_query_failed") from exc
        status = STATUS_MAP.get(str(raw.get("status", "")).casefold(), ProviderStatus.UNKNOWN)
        return ProviderTask(
            upstream_task_id=upstream_task_id, status=status,
            result_url=self.client.extract_video_url(raw) or None,
            error_message=(raw.get("error") or {}).get("message"), usage=raw.get("usage") or {},
            response_redacted=redact(raw),
        )

    async def cancel_task(self, _upstream_task_id: str) -> None:
        raise ProviderError("Microflow 当前不支持取消上游任务", code="cancel_unsupported")

    async def download_result(self, url: str) -> bytes:
        return await self.client.download_video(url)

    async def close(self) -> None:
        self.client.seedance20_key = ""


class CompatibleProvider(MicroflowProvider):
    """Fixed Microflow-compatible protocol with a user-selected safe base URL."""
