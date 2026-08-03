from __future__ import annotations

from app.providers.base import ProviderCapabilities, ProviderStatus, ProviderTask, UnifiedVideoRequest, VideoProvider


class FakeProvider(VideoProvider):
    capabilities = ProviderCapabilities(
        inputs={"reference_image", "reference_video", "reference_audio"},
        resolutions={"480p", "720p", "1080p"}, ratios={"16:9", "9:16", "1:1"},
        min_duration=1, max_duration=60, supports_audio=True, supports_cancel=True,
    )

    def __init__(self, *_args, **_kwargs):
        self.tasks: dict[str, ProviderTask] = {}

    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask:
        self.validate_request(request)
        task = ProviderTask(upstream_task_id="fake-task", status=ProviderStatus.QUEUED, request_redacted=request.model_dump())
        self.tasks[task.upstream_task_id] = task
        return task

    async def query_task(self, upstream_task_id: str) -> ProviderTask:
        return self.tasks.get(upstream_task_id) or ProviderTask(upstream_task_id=upstream_task_id, status=ProviderStatus.RUNNING)

    async def cancel_task(self, upstream_task_id: str) -> None:
        self.tasks[upstream_task_id] = ProviderTask(upstream_task_id=upstream_task_id, status=ProviderStatus.CANCELED)

    async def download_result(self, _url: str) -> bytes:
        return b"fake-video"
