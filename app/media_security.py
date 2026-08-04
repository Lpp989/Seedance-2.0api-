from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

import oss2
from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from app.api.errors import APIError
from app.config import Settings


CHUNK_SIZE = 1024 * 1024
MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
}


@dataclass(frozen=True)
class ValidatedMedia:
    mime: str
    file_type: str
    extension: str
    size: int
    width: int | None = None
    height: int | None = None
    duration: int | None = None


def safe_storage_path(settings: Settings, object_key: str) -> Path:
    clean = (object_key or "").replace("\\", "/").strip().lstrip("/")
    parts = clean.split("/")
    if not clean or any(part in {"", ".", ".."} for part in parts) or ":" in parts[0]:
        raise APIError(404, "media_not_found", "媒体不存在。")
    root = Path(settings.OUTPUT_DIR).resolve()
    candidate = (root / clean).resolve()
    if candidate == root or root not in candidate.parents:
        raise APIError(404, "media_not_found", "媒体不存在。")
    return candidate


def sniff_mime(header: bytes) -> str | None:
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "video/mp4"
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "audio/wav"
    if header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    return None


def _claimed_limit(settings: Settings, content_type: str) -> int:
    category = content_type.partition("/")[0].lower()
    limits = {
        "image": settings.MAX_IMAGE_UPLOAD_MB,
        "audio": settings.MAX_AUDIO_UPLOAD_MB,
        "video": settings.MAX_VIDEO_UPLOAD_MB,
    }
    return limits.get(category, max(limits.values())) * 1024 * 1024


async def spool_upload(file: UploadFile, settings: Settings) -> tuple[Path, int, bytes]:
    temp_root = Path(settings.OUTPUT_DIR) / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_path = (temp_root / f"{uuid.uuid4()}.upload").resolve()
    limit = _claimed_limit(settings, file.content_type or "")
    total = 0
    header = bytearray()
    handle = await asyncio.to_thread(open, temp_path, "xb")
    try:
        while chunk := await file.read(CHUNK_SIZE):
            total += len(chunk)
            if total > limit:
                raise APIError(413, "media_too_large", "文件超过允许大小。")
            if len(header) < 4096:
                header.extend(chunk[: 4096 - len(header)])
            await asyncio.to_thread(handle.write, chunk)
        await asyncio.to_thread(handle.flush)
        if total == 0:
            raise APIError(422, "invalid_media", "文件为空。")
        return temp_path, total, bytes(header)
    except BaseException:
        await asyncio.to_thread(handle.close)
        temp_path.unlink(missing_ok=True)
        raise
    finally:
        if not handle.closed:
            await asyncio.to_thread(handle.close)


def _probe_av(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,width,height:format=duration", "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError("media decode failed")
    return json.loads(result.stdout)


def _validate_sync(path: Path, size: int, header: bytes, settings: Settings) -> ValidatedMedia:
    mime = sniff_mime(header)
    if mime not in MIME_EXTENSIONS:
        raise APIError(422, "unsupported_media_type", "无法识别或不支持该媒体格式。")
    file_type = mime.split("/", 1)[0]
    limits = {
        "image": settings.MAX_IMAGE_UPLOAD_MB,
        "audio": settings.MAX_AUDIO_UPLOAD_MB,
        "video": settings.MAX_VIDEO_UPLOAD_MB,
    }
    if size > limits[file_type] * 1024 * 1024:
        raise APIError(413, "media_too_large", "文件超过允许大小。")
    if file_type == "image":
        try:
            with Image.open(path) as image:
                width, height = image.size
                if width * height > settings.MAX_IMAGE_PIXELS:
                    raise APIError(422, "image_pixel_limit", "图片像素数超过安全限制。")
                if Image.MIME.get(image.format) != mime:
                    raise APIError(422, "mime_mismatch", "文件内容与媒体格式不一致。")
                image.verify()
            with Image.open(path) as image:
                image.load()
        except APIError:
            raise
        except (UnidentifiedImageError, OSError, SyntaxError) as exc:
            raise APIError(422, "invalid_media", "图片无法安全解码。") from exc
        return ValidatedMedia(mime, file_type, MIME_EXTENSIONS[mime], size, width, height)
    try:
        probe = _probe_av(path)
        streams = probe.get("streams") or []
        expected_stream = "video" if file_type == "video" else "audio"
        stream = next(item for item in streams if item.get("codec_type") == expected_stream)
        duration = int(float((probe.get("format") or {}).get("duration") or 0))
    except (ValueError, TypeError, StopIteration, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        raise APIError(422, "invalid_media", "媒体无法安全解码。") from exc
    width = int(stream.get("width") or 0) if file_type == "video" else None
    height = int(stream.get("height") or 0) if file_type == "video" else None
    if file_type == "video" and (
        duration > settings.MAX_VIDEO_DURATION_SECONDS
        or (width or 0) > settings.MAX_VIDEO_WIDTH
        or (height or 0) > settings.MAX_VIDEO_HEIGHT
    ):
        raise APIError(422, "video_dimension_limit", "视频时长或分辨率超过安全限制。")
    return ValidatedMedia(mime, file_type, MIME_EXTENSIONS[mime], size, width, height, duration)


async def validate_spooled_media(path: Path, size: int, header: bytes, settings: Settings) -> ValidatedMedia:
    return await asyncio.to_thread(_validate_sync, path, size, header, settings)


async def persist_spooled_media(path: Path, object_key: str, media: ValidatedMedia, settings: Settings) -> str:
    if settings.OSS_ENABLED:
        auth = oss2.Auth(settings.OSS_KEY_ID, settings.OSS_ACCESSKEY)
        bucket = oss2.Bucket(auth, settings.OSS_ENDPOINT, settings.OSS_BUCKET_NAME)
        await asyncio.to_thread(
            bucket.put_object_from_file,
            object_key,
            str(path),
            headers={"Content-Type": media.mime},
        )
        path.unlink(missing_ok=True)
        return "oss"
    destination = safe_storage_path(settings, object_key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(os.replace, path, destination)
    return "local"


async def delete_stored_object(settings: Settings, object_key: str, backend: str = "local") -> None:
    if backend == "oss":
        if not settings.OSS_ENABLED:
            raise RuntimeError("OSS storage is not configured")
        auth = oss2.Auth(settings.OSS_KEY_ID, settings.OSS_ACCESSKEY)
        bucket = oss2.Bucket(auth, settings.OSS_ENDPOINT, settings.OSS_BUCKET_NAME)
        await asyncio.to_thread(bucket.delete_object, object_key)
        return
    if backend != "local":
        raise ValueError("unsupported storage backend")
    path = safe_storage_path(settings, object_key)
    await asyncio.to_thread(path.unlink, True)


async def save_local_object(settings: Settings, object_key: str, data: bytes) -> None:
    path = safe_storage_path(settings, object_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4()}.tmp")
    try:
        await asyncio.to_thread(temporary.write_bytes, data)
        await asyncio.to_thread(os.replace, temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
