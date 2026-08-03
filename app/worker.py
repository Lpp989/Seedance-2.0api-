from __future__ import annotations

import asyncio
import random
import signal
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.encryption import CredentialCipher
from app.db import DatabaseManager
from app.db.models import MediaLibraryItem, ProviderMapping, Task, UserApiCredential
from app.dailylogger import daily_logger
from app.media_security import safe_storage_path, save_local_object
from app.media_cleanup import run_media_cleanup_once
from app.observability import WORKER_LEASES, WORKER_TASK_LATENCY, WORKER_TASKS
from app.providers.base import ProviderError, ProviderStatus
from app.providers.registry import provider_context
from app.thumbnail_utils import extract_video_thumbnail


ACTIVE_STATUSES = ("queued", "running", "finalizing")
logger = daily_logger.get_logger()


async def claim_due_tasks(
    session: AsyncSession,
    owner: str,
    *,
    limit: int = 10,
    lease_seconds: int = 90,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    current = now or datetime.now(timezone.utc)
    statement = (
        select(Task)
        .where(
            Task.status.in_(ACTIVE_STATUSES),
            or_(Task.next_poll_at.is_(None), Task.next_poll_at <= current),
            or_(Task.lease_expires_at.is_(None), Task.lease_expires_at < current),
        )
        .order_by(Task.next_poll_at.asc().nullsfirst(), Task.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    tasks = list(await session.scalars(statement))
    expiry = current + timedelta(seconds=lease_seconds)
    for task in tasks:
        task.lease_owner = owner
        task.lease_expires_at = expiry
    await session.flush()
    return [task.id for task in tasks]


def retry_delay(attempt: int) -> float:
    return min(300.0, (2 ** min(max(attempt, 1), 8)) + random.uniform(0.0, 1.0))


async def process_task(
    manager: DatabaseManager,
    settings: Settings,
    task_id: uuid.UUID,
    owner: str,
    *,
    provider_overrides=None,
) -> None:
    started = time.perf_counter()
    provider_label = "unknown"
    async with manager.session_factory() as session:
        task = await session.scalar(select(Task).where(Task.id == task_id, Task.lease_owner == owner))
        if task is None or task.status not in ACTIVE_STATUSES:
            WORKER_TASKS.labels("stale", provider_label).inc()
            return
        provider_label = task.provider_type or "unknown"
        credential = await session.scalar(select(UserApiCredential).where(
            UserApiCredential.id == task.credential_id,
            UserApiCredential.user_id == task.user_id,
        ))
        if credential is None:
            task.status = "failed"
            task.error_message = "任务原 API 配置不可用"
            task.lease_owner = None
            task.lease_expires_at = None
            await session.commit()
            WORKER_TASKS.labels("failed", provider_label).inc()
            WORKER_TASK_LATENCY.labels(provider_label).observe(time.perf_counter() - started)
            return
        mapping = await session.scalar(select(ProviderMapping).where(ProviderMapping.id == task.mapping_id)) if task.mapping_id else None
        upstream_task_id = task.upstream_task_id
        if not upstream_task_id:
            task.status = "failed"
            task.error_message = "缺少上游任务 ID"
            task.lease_owner = None
            task.lease_expires_at = None
            await session.commit()
            WORKER_TASKS.labels("failed", provider_label).inc()
            WORKER_TASK_LATENCY.labels(provider_label).observe(time.perf_counter() - started)
            return

    try:
        async with provider_context(
            credential, CredentialCipher.from_settings(settings),
            mapping=mapping.mapping if mapping else None, upstream_model=task.upstream_model,
            provider_overrides=provider_overrides,
        ) as provider:
            result = await provider.query_task(upstream_task_id)
            video_data = None
            if result.status == ProviderStatus.SUCCEEDED:
                if not result.result_url:
                    raise ProviderError("完成响应缺少结果地址", code="missing_result_url")
                async with manager.session_factory() as session:
                    locked = await session.scalar(
                        select(Task).where(Task.id == task_id, Task.lease_owner == owner).with_for_update()
                    )
                    if locked is None:
                        return
                    locked.status = "finalizing"
                    locked.finalization_lock = owner
                    locked.finalization_started_at = datetime.now(timezone.utc)
                    locked.lease_expires_at = datetime.now(timezone.utc) + timedelta(
                        seconds=settings.WORKER_FINALIZATION_LEASE_SECONDS
                    )
                    await session.commit()
                video_data = await provider.download_result(result.result_url)
    except Exception as exc:
        async with manager.session_factory() as session:
            task = await session.scalar(select(Task).where(Task.id == task_id, Task.lease_owner == owner))
            if task:
                task.attempt_count += 1
                task.last_provider_error = type(exc).__name__[:200]
                if task.attempt_count >= settings.WORKER_MAX_ATTEMPTS:
                    task.status = "failed"
                    task.error_message = "上游处理重试次数已耗尽"
                    task.next_poll_at = None
                else:
                    task.status = "running"
                    task.next_poll_at = datetime.now(timezone.utc) + timedelta(seconds=retry_delay(task.attempt_count))
                task.finalization_lock = None
                task.finalization_started_at = None
                task.lease_owner = None
                task.lease_expires_at = None
                await session.commit()
        WORKER_TASKS.labels("retry", provider_label).inc()
        WORKER_TASK_LATENCY.labels(provider_label).observe(time.perf_counter() - started)
        logger.warning(
            "worker provider attempt failed",
            extra={"task_id": str(task_id), "provider": provider_label, "latency_ms": round((time.perf_counter() - started) * 1000, 2)},
        )
        return

    async with manager.session_factory() as session:
        task = await session.scalar(select(Task).where(Task.id == task_id, Task.lease_owner == owner))
        if task is None:
            return
        task.response_payload_redacted = result.response_redacted
        task.last_provider_error = None
        task.attempt_count = 0
        if result.status == ProviderStatus.SUCCEEDED and video_data is not None:
            existing = await session.scalar(select(MediaLibraryItem).where(
                MediaLibraryItem.task_id == task.id, MediaLibraryItem.source_type == "generated"
            ))
            if existing is None:
                # A deterministic key makes a crash after the object write safe to replay.
                storage_path = f"users/{task.user_id}/videos/{task.id}.mp4"
                await save_local_object(settings, storage_path, video_data)
                thumbnail_object_key = f"users/{task.user_id}/thumbnails/{task.id}.jpg"
                thumbnail_path: str | None = thumbnail_object_key
                try:
                    thumbnail_data = await extract_video_thumbnail(str(safe_storage_path(settings, storage_path)))
                    await save_local_object(settings, thumbnail_object_key, thumbnail_data)
                except RuntimeError:
                    # A missing/broken thumbnail must not hide an otherwise valid result.
                    # The deterministic key makes a later repair job safe to repeat.
                    thumbnail_path = None
                    logger.warning("Worker could not create thumbnail: task_id=%s", task.id)
                existing = MediaLibraryItem(
                    user_id=task.user_id, name=f"generated-{task.id}.mp4", file_type="video",
                    media_type="video/mp4", file_size=len(video_data), storage_path=storage_path,
                    storage_backend="local",
                    thumbnail_path=thumbnail_path,
                    source_type="generated", task_id=task.id, conversation_id=task.conversation_id,
                    duration=task.duration, metadata_json={"provider": task.provider_type, "model": task.upstream_model},
                )
                session.add(existing)
                await session.flush()
            task.video_url = existing.storage_path
            task.status = "succeeded"
            task.next_poll_at = None
        elif result.status in {ProviderStatus.FAILED, ProviderStatus.CANCELED}:
            task.status = result.status.value
            task.error_message = result.error_message or "上游任务失败"
        else:
            task.status = result.status.value if result.status != ProviderStatus.UNKNOWN else "running"
            task.next_poll_at = datetime.now(timezone.utc) + timedelta(seconds=10)
        task.lease_owner = None
        task.lease_expires_at = None
        task.finalization_lock = None
        await session.commit()
        WORKER_TASKS.labels(task.status, provider_label).inc()
        WORKER_TASK_LATENCY.labels(provider_label).observe(time.perf_counter() - started)
        logger.info(
            "worker task processed",
            extra={"task_id": str(task_id), "provider": provider_label, "latency_ms": round((time.perf_counter() - started) * 1000, 2)},
        )


class WorkerService:
    def __init__(self, settings: Settings, *, owner: str | None = None, provider_overrides=None):
        self.settings = settings
        self.manager = DatabaseManager(settings)
        self.owner = owner or f"worker-{uuid.uuid4()}"
        self.provider_overrides = provider_overrides
        self.stopping = asyncio.Event()

    def request_stop(self) -> None:
        self.stopping.set()

    async def run_once(self) -> int:
        async with self.manager.session_factory() as session:
            task_ids = await claim_due_tasks(
                session,
                self.owner,
                limit=self.settings.WORKER_BATCH_SIZE,
                lease_seconds=self.settings.WORKER_LEASE_SECONDS,
            )
            await session.commit()
        if task_ids:
            WORKER_LEASES.labels("claimed").inc(len(task_ids))
        await asyncio.gather(*[
            process_task(self.manager, self.settings, task_id, self.owner, provider_overrides=self.provider_overrides)
            for task_id in task_ids
        ])
        cleanup_count = await run_media_cleanup_once(self.manager, self.settings, self.owner)
        return len(task_ids) + cleanup_count

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(signum, self.request_stop)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            while not self.stopping.is_set():
                claimed = await self.run_once()
                if not claimed:
                    try:
                        await asyncio.wait_for(
                            self.stopping.wait(),
                            timeout=self.settings.WORKER_POLL_INTERVAL_SECONDS,
                        )
                    except TimeoutError:
                        pass
        finally:
            await self.manager.dispose()
