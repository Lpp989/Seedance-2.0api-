import os
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app.config import settings
from app import oss_client


REAL_ASYNC_CLIENT = httpx.AsyncClient


class TempFileStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_upload_returns_direct_download_url(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["content_type"] = request.headers.get("content-type", "")
            captured["body"] = request.content
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "success": True,
                    "files": [{"id": "audio123", "url": "https://tempfile.org/audio123/"}],
                },
                request=request,
            )

        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return REAL_ASYNC_CLIENT(transport=transport, **kwargs)

        with tempfile.TemporaryDirectory() as output_dir:
            audio_path = os.path.join(output_dir, "upload", "reference.mp3")
            os.makedirs(os.path.dirname(audio_path))
            with open(audio_path, "wb") as audio:
                audio.write(b"fake-mp3")

            with (
                patch.object(settings, "OUTPUT_DIR", output_dir),
                patch.object(settings, "TEMPFILE_ENABLED", True),
                patch.object(settings, "TEMPFILE_EXPIRY_HOURS", 6),
                patch.object(settings, "OSS_KEY_ID", ""),
                patch.object(settings, "OSS_ACCESSKEY", ""),
                patch.object(settings, "OSS_BUCKET_NAME", ""),
                patch("app.oss_client.httpx.AsyncClient", side_effect=client_factory),
            ):
                oss_client._tempfile_url_cache.clear()
                url = await oss_client.get_api_url("upload/reference.mp3", "audio")

        self.assertEqual("https://tempfile.org/audio123/download", url)
        self.assertIn("multipart/form-data", captured["content_type"])
        self.assertIn(b"name=\"expiryHours\"", captured["body"])
        self.assertIn(b"\r\n6\r\n", captured["body"])


if __name__ == "__main__":
    unittest.main()
