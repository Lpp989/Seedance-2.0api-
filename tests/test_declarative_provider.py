from __future__ import annotations

import unittest

import httpx
from unittest.mock import AsyncMock

from app.providers.base import ProviderError, ProviderStatus, UnifiedVideoRequest
from app.providers.declarative import DeclarativeRESTProvider
from app.providers.microflow import MicroflowProvider
from app.volcano_api import VolcanoGatewayError


MAPPING = {
    "auth": {"kind": "header", "header_name": "X-API-Key", "value_template": "{{api_key}}"},
    "create": {"method": "POST", "path": "/jobs", "body": {"prompt": "{{prompt}}", "model": "{{model}}"}, "max_retries": 3},
    "query": {"method": "GET", "path": "/jobs/{{upstream_task_id}}", "max_retries": 2},
    "cancel": {"method": "DELETE", "path": "/jobs/{{upstream_task_id}}"},
    "response": {"task_id_path": "$.data.id", "status_path": "data.status", "result_url_path": "data.url", "error_path": "data.error"},
}


class DeclarativeProviderContractTests(unittest.IsolatedAsyncioTestCase):
    def request(self):
        return UnifiedVideoRequest(model="demo", prompt="hello", duration=5, ratio="16:9", resolution="720p", generate_audio=False)

    async def test_create_query_cancel_and_redaction_contract(self):
        calls = []
        def handler(request: httpx.Request):
            calls.append(request)
            if request.method == "POST":
                return httpx.Response(200, json={"data": {"id": "job-1", "status": "queued", "url": None, "error": None}})
            if request.method == "GET":
                return httpx.Response(200, json={"data": {"id": "job-1", "status": "succeeded", "url": "https://cdn.example/video?sig=secret", "error": None}})
            return httpx.Response(200, json={"data": {"id": "job-1", "status": "cancelled", "url": None, "error": None}})
        provider = DeclarativeRESTProvider("https://api.example", "super-secret", MAPPING, transport=httpx.MockTransport(handler))
        created = await provider.create_task(self.request())
        self.assertEqual(ProviderStatus.QUEUED, created.status)
        self.assertNotIn("super-secret", str(created.request_redacted))
        queried = await provider.query_task("job-1")
        self.assertEqual(ProviderStatus.SUCCEEDED, queried.status)
        self.assertEqual("https://cdn.example/video?sig=secret", queried.result_url)
        self.assertNotIn("sig=secret", str(queried.response_redacted))
        await provider.cancel_task("job-1")
        self.assertEqual(["POST", "GET", "DELETE"], [call.method for call in calls])

    async def test_create_never_retries_and_bad_or_large_responses_fail_closed(self):
        attempts = 0
        def failing(_request: httpx.Request):
            nonlocal attempts
            attempts += 1
            return httpx.Response(503, json={"error": "busy"})
        provider = DeclarativeRESTProvider("https://api.example", "key", MAPPING, transport=httpx.MockTransport(failing))
        with self.assertRaises(ProviderError):
            await provider.create_task(self.request())
        self.assertEqual(1, attempts)

        def invalid(_request: httpx.Request):
            return httpx.Response(200, content=b"not-json", headers={"content-type": "text/plain"})
        provider = DeclarativeRESTProvider("https://api.example", "key", MAPPING, transport=httpx.MockTransport(invalid))
        with self.assertRaises(ProviderError):
            await provider.create_task(self.request())


class MicroflowProviderContractTests(unittest.IsolatedAsyncioTestCase):
    def request(self):
        return UnifiedVideoRequest(model="configured-model", prompt="hello", duration=5, ratio="16:9", resolution="720p")

    async def test_create_query_completion_cancel_and_unknown_submission(self):
        provider = MicroflowProvider("https://gateway.example", "private", model="configured-model")
        provider.client.create_video_task = AsyncMock(return_value={
            "id": "up-1", "api_request_raw": {"model": "configured-model"},
            "api_response_raw": {"id": "up-1", "authorization": "must-redact"},
        })
        created = await provider.create_task(self.request())
        self.assertEqual(ProviderStatus.QUEUED, created.status)
        self.assertNotIn("must-redact", str(created.response_redacted))
        provider.client.query_task = AsyncMock(return_value={
            "status": "succeeded", "content": {"video_url": "https://cdn.example/v.mp4?signature=secret"},
        })
        provider.client.extract_video_url = lambda raw: raw["content"]["video_url"]
        queried = await provider.query_task("up-1")
        self.assertEqual(ProviderStatus.SUCCEEDED, queried.status)
        with self.assertRaises(ProviderError) as cancel:
            await provider.cancel_task("up-1")
        self.assertEqual("cancel_unsupported", cancel.exception.code)
        provider.client.create_video_task = AsyncMock(side_effect=VolcanoGatewayError("timeout"))
        with self.assertRaises(ProviderError) as unknown:
            await provider.create_task(self.request())
        self.assertTrue(unknown.exception.submission_unknown)
