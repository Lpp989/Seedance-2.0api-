from __future__ import annotations

import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app.api.errors import APIError
from app.config import load_settings
from app.media_security import _validate_sync, safe_storage_path, sniff_mime


def image_bytes(size: tuple[int, int] = (2, 2)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, "blue").save(output, format="PNG")
    return output.getvalue()


class MediaSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.settings = load_settings(
            APP_ENV="test",
            OUTPUT_DIR=str(Path(self.tempdir.name) / "output"),
            START_EMBEDDED_WORKER=False,
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def write(self, data: bytes) -> Path:
        path = Path(self.tempdir.name) / "media.bin"
        path.write_bytes(data)
        return path

    def test_signature_sniffing_and_path_traversal(self):
        self.assertEqual("image/png", sniff_mime(image_bytes()))
        self.assertEqual("video/mp4", sniff_mime(b"\x00\x00\x00\x18ftypisom"))
        self.assertIsNone(sniff_mime(b"not-media"))
        expected = Path(self.settings.OUTPUT_DIR).resolve() / "users" / "abc" / "uploads" / "x.png"
        self.assertEqual(expected, safe_storage_path(self.settings, "users/abc/uploads/x.png"))
        for malicious in ("../secret", "users/abc/../../secret", "C:\\Windows\\secret"):
            with self.subTest(malicious=malicious), self.assertRaises(APIError):
                safe_storage_path(self.settings, malicious)

    def test_pixel_bomb_and_truncated_image_are_rejected(self):
        self.settings.MAX_IMAGE_PIXELS = 1_000_000
        large = image_bytes((1001, 1000))
        with self.assertRaises(APIError) as raised:
            _validate_sync(self.write(large), len(large), large[:4096], self.settings)
        self.assertEqual("image_pixel_limit", raised.exception.code)
        truncated = image_bytes()[:20]
        with self.assertRaises(APIError) as raised:
            _validate_sync(self.write(truncated), len(truncated), truncated, self.settings)
        self.assertEqual("invalid_media", raised.exception.code)

    def test_video_probe_enforces_decode_duration_and_resolution(self):
        header = b"\x00\x00\x00\x18ftypisom"
        path = self.write(header)
        valid_probe = {
            "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
            "format": {"duration": "9.4"},
        }
        with patch("app.media_security._probe_av", return_value=valid_probe):
            media = _validate_sync(path, len(header), header, self.settings)
        self.assertEqual(("video/mp4", 1280, 720, 9), (media.mime, media.width, media.height, media.duration))
        invalid_probe = {
            "streams": [{"codec_type": "video", "width": 7680, "height": 4320}],
            "format": {"duration": "3601"},
        }
        with patch("app.media_security._probe_av", return_value=invalid_probe):
            with self.assertRaises(APIError) as raised:
                _validate_sync(path, len(header), header, self.settings)
        self.assertEqual("video_dimension_limit", raised.exception.code)
