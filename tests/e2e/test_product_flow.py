from __future__ import annotations

import asyncio
import os
import socket
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from playwright.async_api import async_playwright

from app.config import load_settings
from app.db import DatabaseManager
from app.db.base import Base
from app.factory import create_app
from app.providers.base import ProviderStatus, ProviderTask, UnifiedVideoRequest
from app.providers.fake import FakeProvider
from app.worker import WorkerService
from tests.test_auth import InMemoryRedisManager


async def public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


async def successful_probe(_url: str, _key: str) -> tuple[bool, str]:
    return True, "Mock API 可用（未创建任务）"


class BrowserFakeProvider(FakeProvider):
    async def create_task(self, request: UnifiedVideoRequest) -> ProviderTask:
        self.validate_request(request)
        return ProviderTask(
            upstream_task_id=f"fake-{uuid.uuid4()}",
            status=ProviderStatus.QUEUED,
            request_redacted={"model": request.model},
        )

    async def query_task(self, upstream_task_id: str) -> ProviderTask:
        return ProviderTask(
            upstream_task_id=upstream_task_id,
            status=ProviderStatus.SUCCEEDED,
            result_url="https://provider.invalid/result.mp4",
        )

    async def download_result(self, _url: str) -> bytes:
        return b"offline-fake-video"


@unittest.skipUnless(os.getenv("RUN_BROWSER_E2E") == "1", "set RUN_BROWSER_E2E=1 for Playwright")
class ProductFlowE2E(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.port = self.socket.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        db_path = (Path(self.tempdir.name) / "e2e.db").as_posix()
        self.settings = load_settings(
            APP_ENV="test",
            DATABASE_URL=f"sqlite+aiosqlite:///{db_path}",
            SQLITE_DB_PATH=str(Path(self.tempdir.name) / "legacy.db"),
            OUTPUT_DIR=str(Path(self.tempdir.name) / "outputs"),
            ALLOWED_ORIGINS=self.base_url,
            ACCESS_TOKEN_TTL_SECONDS=900,
            START_EMBEDDED_WORKER=False,
            WORKER_POLL_INTERVAL_SECONDS=0.1,
        )
        self.database = DatabaseManager(self.settings)
        async with self.database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.app = create_app(
            self.settings,
            database_manager=self.database,
            redis_manager=InMemoryRedisManager(),
        )
        self.app.state.provider_resolver = public_resolver
        self.app.state.provider_probe = successful_probe
        self.app.state.provider_overrides = {"microflow": BrowserFakeProvider}
        config = uvicorn.Config(self.app, log_level="warning", lifespan="on")
        self.server = uvicorn.Server(config)
        self.server_task = asyncio.create_task(self.server.serve(sockets=[self.socket]))
        while not self.server.started:
            await asyncio.sleep(0.01)
        self.worker = WorkerService(
            self.settings,
            owner="e2e-worker",
            provider_overrides={"microflow": BrowserFakeProvider},
        )
        self.thumbnail_patch = patch(
            "app.worker.extract_video_thumbnail",
            new=AsyncMock(return_value=b"offline-thumbnail"),
        )
        self.thumbnail_patch.start()
        self.worker_task = asyncio.create_task(self.worker.run())
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(headless=True)

    async def asyncTearDown(self):
        await self.browser.close()
        await self.playwright.stop()
        self.worker.request_stop()
        await asyncio.wait_for(self.worker_task, timeout=10)
        self.server.should_exit = True
        await asyncio.wait_for(self.server_task, timeout=10)
        await self.database.dispose()
        self.thumbnail_patch.stop()
        self.socket.close()
        self.tempdir.cleanup()

    async def register(self, page, username: str, email: str) -> None:
        await page.goto(f"{self.base_url}/login")
        await page.get_by_role("button", name="注册").click()
        form = page.locator("#register-form")
        await form.get_by_label("用户名", exact=True).fill(username)
        await form.get_by_label("邮箱", exact=True).fill(email)
        await form.get_by_label("密码", exact=True).fill("Secure123")
        await form.get_by_role("button", name="创建账号").click()
        await page.wait_for_url(f"{self.base_url}/")

    async def test_first_run_mock_generation_isolated_mobile_and_draft_safe(self):
        context = await self.browser.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        page_errors: list[str] = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        await self.register(page, "alice", "alice-e2e@example.com")
        await page.wait_for_timeout(500)
        self.assertGreater(
            await page.get_by_role("button", name="进入工作台").count(),
            0,
            f"page errors={page_errors}; body={await page.locator('body').inner_text()}",
        )
        await page.wait_for_function("document.body._x_dataStack?.[0]?.appReady === true")
        await page.get_by_role("button", name="进入工作台").click()
        await page.wait_for_function("document.body._x_dataStack?.[0]?.currentView === 'generator'")
        onboarding_state = await page.evaluate(
            "({needs: document.body._x_dataStack?.[0]?.needsCredentialSetup, "
            "models: Object.keys(document.body._x_dataStack?.[0]?.models || {})})"
        )
        self.assertTrue(onboarding_state["needs"], f"unexpected onboarding state: {onboarding_state}")
        await page.get_by_text("先连接一套你自己的 API").wait_for()
        await page.get_by_role("button", name="前往 API 设置").click()
        await page.wait_for_timeout(300)
        self.assertGreater(
            await page.locator("#credential-name").count(),
            0,
            f"page errors={page_errors}; body={await page.locator('body').inner_text()}",
        )
        await page.get_by_label("配置名称").fill("Mock API")
        await page.get_by_label("API 地址").fill("https://api.example.com")
        await page.get_by_label("API Key").fill("offline-test-key")
        await page.get_by_role("button", name="安全保存").click()
        await page.get_by_text("已安全保存").wait_for()
        await page.get_by_role("button", name="编辑/模型").click()
        await page.get_by_label("显示名").fill("Fake Model")
        await page.get_by_label("上游 model").fill("fake-model")
        await page.get_by_role("button", name="添加", exact=True).click()
        await page.get_by_text("Fake Model → fake-model").wait_for()
        await page.get_by_role("button", name="生成器").click()
        await page.get_by_role("button", name="新建对话").click()
        prompt = page.locator("#generatorPromptInput")
        await prompt.fill("a fully offline browser test")
        await page.wait_for_timeout(100)
        stored_draft = await page.evaluate("localStorage.getItem('seedance_generator_draft')")
        self.assertIn("a fully offline browser test", stored_draft or "")
        await context.add_cookies([{
            "name": "access_token",
            "value": "expired-for-e2e",
            "url": self.base_url,
            "httpOnly": True,
            "sameSite": "Lax",
        }])
        await page.reload()
        await page.wait_for_function("document.body._x_dataStack?.[0]?.appReady === true")
        await page.get_by_role("button", name="进入工作台").click()
        await page.locator("#generatorPromptInput").wait_for()
        restored_state = await page.evaluate("document.body._x_dataStack?.[0]?.promptText")
        restored_draft = await page.evaluate("localStorage.getItem('seedance_generator_draft')")
        self.assertEqual(
            "a fully offline browser test",
            await page.locator("#generatorPromptInput").input_value(),
            f"state={restored_state}; draft={restored_draft}",
        )
        await page.wait_for_function(
            "document.body._x_dataStack?.[0]?.currentView === 'generator' && "
            "document.body._x_dataStack?.[0]?.currentConversation?.id && "
            "document.body._x_dataStack?.[0]?.needsCredentialSetup === false"
        )
        await page.get_by_role("button", name="提交视频生成任务").click(force=True)
        await page.get_by_role("dialog").get_by_role("button", name="确定").click()
        await page.get_by_text("视频生成成功").wait_for(timeout=20_000)
        alice_media = await page.evaluate("fetch('/api/media/library').then(r => r.json())")
        self.assertEqual(1, len(alice_media["media"]))
        alice_media_id = alice_media["media"][0]["id"]

        mobile = await self.browser.new_context(viewport={"width": 390, "height": 844})
        bob = await mobile.new_page()
        await self.register(bob, "bob", "bob-e2e@example.com")
        await bob.wait_for_function("document.body._x_dataStack?.[0]?.appReady === true")
        await bob.get_by_role("button", name="进入工作台").click()
        dimensions = await bob.evaluate("({width: document.documentElement.scrollWidth, viewport: innerWidth})")
        self.assertLessEqual(dimensions["width"], dimensions["viewport"])
        bob_tasks = await bob.evaluate("fetch('/api/tasks').then(r => r.json())")
        bob_media = await bob.evaluate("fetch('/api/media/library').then(r => r.json())")
        foreign_status = await bob.evaluate(
            "id => fetch(`/api/media/${id}/content`).then(r => r.status)", alice_media_id
        )
        self.assertEqual([], bob_tasks["tasks"])
        self.assertEqual([], bob_media["media"])
        self.assertEqual(404, foreign_status)
        await bob.get_by_role("button", name="退出登录").click()
        await bob.wait_for_url(f"{self.base_url}/login")
        await mobile.close()
        await context.close()
