import os
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app.config import settings
from app import oss_client


REAL_ASYNC_CLIENT = httpx.AsyncClient


class ImgBBStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_imgbb_upload_returns_https_url_and_sets_expiration(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["content_type"] = request.headers.get("content-type", "")
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"data": {"url": "https://i.ibb.co/test/reference.jpg"}, "success": True},
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with tempfile.TemporaryDirectory() as output_dir:
            image_path = os.path.join(output_dir, "upload", "reference.jpg")
            os.makedirs(os.path.dirname(image_path))
            with open(image_path, "wb") as image:
                image.write(b"fake-jpeg")

            with (
                patch.object(settings, "OUTPUT_DIR", output_dir),
                patch.object(settings, "IMGBB_API_KEY", "test-key"),
                patch.object(settings, "IMGBB_EXPIRATION", 3600),
                patch.object(settings, "OSS_KEY_ID", ""),
                patch.object(settings, "OSS_ACCESSKEY", ""),
                patch.object(settings, "OSS_BUCKET_NAME", ""),
                patch("app.oss_client.httpx.AsyncClient", side_effect=client_factory),
            ):
                oss_client._imgbb_url_cache.clear()
                url = await oss_client.get_api_url("upload/reference.jpg", "image")

        self.assertEqual("https://i.ibb.co/test/reference.jpg", url)
        self.assertIn("expiration=3600", captured["url"])
        self.assertIn("multipart/form-data", captured["content_type"])

    async def test_imgbb_retries_transient_timeout(self):
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise httpx.ConnectTimeout("temporary timeout", request=request)
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={"data": {"url": "https://i.ibb.co/test/retried.jpg"}},
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with tempfile.TemporaryDirectory() as output_dir:
            image_path = os.path.join(output_dir, "upload", "retry.jpg")
            os.makedirs(os.path.dirname(image_path))
            with open(image_path, "wb") as image:
                image.write(b"fake-jpeg")

            with (
                patch.object(settings, "OUTPUT_DIR", output_dir),
                patch.object(settings, "IMGBB_API_KEY", "test-key"),
                patch.object(settings, "OSS_KEY_ID", ""),
                patch.object(settings, "OSS_ACCESSKEY", ""),
                patch.object(settings, "OSS_BUCKET_NAME", ""),
                patch("app.oss_client.httpx.AsyncClient", side_effect=client_factory),
                patch("app.oss_client.asyncio.sleep", return_value=None),
            ):
                oss_client._imgbb_url_cache.clear()
                url = await oss_client.get_api_url("upload/retry.jpg", "image")

        self.assertEqual(3, attempts)
        self.assertEqual("https://i.ibb.co/test/retried.jpg", url)


if __name__ == "__main__":
    unittest.main()
