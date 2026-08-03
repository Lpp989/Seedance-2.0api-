import unittest
import json
from unittest.mock import patch

import httpx

from app.config import settings
from app.volcano_api import VolcanoAPIError, VolcanoVideoAPI

REAL_ASYNC_CLIENT = httpx.AsyncClient


class MicroflowAPITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = VolcanoVideoAPI("https://gateway.microflow.example", "test-api-key")
        self.api.seedance20_url = "https://gateway.microflow.ai"
        self.api.seedance20_key = "test-key"
        self.model = settings.SEEDANCE20_MODEL_ID

    def test_ui_model_defaults_to_standard(self):
        self.assertEqual(
            "doubao-seedance-2-0-260128",
            settings.MODELS["seedance-2.0"]["id"],
        )

    def test_fast_model_is_available_without_1080p(self):
        fast = settings.MODELS["seedance-2.0-fast"]
        self.assertEqual("doubao-seedance-2-0-fast-260128", fast["id"])
        self.assertEqual(["480p", "720p"], fast["resolutions"])

    async def test_create_and_query_use_distinct_microflow_paths(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append((request.method, request.url.path))
            if request.method == "POST":
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    json={"id": "task-123", "status": "queued"},
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"id": "task-123", "status": "running"},
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with patch("app.volcano_api.httpx.AsyncClient", side_effect=client_factory):
            created = await self.api.create_video_task(model=self.model, prompt="test")
            queried = await self.api.query_task("task-123", model=self.model, max_retries=1)

        self.assertEqual("task-123", created["id"])
        self.assertEqual("running", queried["status"])
        self.assertEqual(
            [
                ("POST", "/seedance/v1/video/generations"),
                ("GET", "/seedance/v1/videos/task-123"),
            ],
            requests,
        )

    async def test_non_json_response_has_clear_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html>gateway error</html>",
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with patch("app.volcano_api.httpx.AsyncClient", side_effect=client_factory):
            with self.assertRaises(VolcanoAPIError) as caught:
                await self.api.query_task("task-123", model=self.model, max_retries=1)

        message = str(caught.exception)
        self.assertIn("status=200", message)
        self.assertIn("响应正文已省略", message)
        self.assertNotIn("gateway error", message)

    async def test_create_retries_transient_gateway_errors(self):
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                return httpx.Response(502, text="bad gateway", request=request)
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"id": "task-after-retry", "status": "queued"},
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with (
            patch("app.volcano_api.httpx.AsyncClient", side_effect=client_factory),
            patch("app.volcano_api.asyncio.sleep", return_value=None),
        ):
            result = await self.api.create_video_task(
                model=self.model,
                prompt="test with image",
                reference_image_url="data:image/jpeg;base64,abc",
                max_retries=3,
            )

        self.assertEqual(3, attempts)
        self.assertEqual("task-after-retry", result["id"])

    async def test_create_does_not_retry_by_default(self):
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            return httpx.Response(502, text="bad gateway", request=request)

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with patch("app.volcano_api.httpx.AsyncClient", side_effect=client_factory):
            with self.assertRaises(VolcanoAPIError):
                await self.api.create_video_task(model=self.model, prompt="only once")

        self.assertEqual(1, attempts)

    async def test_standard_model_sends_1080p_resolution(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content))
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"id": "task-1080p", "status": "queued"},
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with patch("app.volcano_api.httpx.AsyncClient", side_effect=client_factory):
            await self.api.create_video_task(
                model=settings.SEEDANCE20_STANDARD_MODEL_ID,
                prompt="1080p test",
                resolution="1080p",
            )

        self.assertEqual("doubao-seedance-2-0-260128", captured["model"])
        self.assertEqual("1080p", captured["resolution"])

    def test_persistent_video_url_has_priority(self):
        result = {
            "content": {
                "persistent_video_url": "https://cdn/persistent.mp4",
                "video_url": "https://cdn/temporary.mp4",
            }
        }
        self.assertEqual(
            "https://cdn/persistent.mp4",
            self.api.extract_video_url(result),
        )

        self.assertEqual(
            "https://cdn/temporary.mp4",
            self.api.extract_video_url({"content": {"video_url": "https://cdn/temporary.mp4"}}),
        )

if __name__ == "__main__":
    unittest.main()
