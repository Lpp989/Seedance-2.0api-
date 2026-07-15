import asyncio
import platform
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import aiosqlite
import httpx
from dotenv import set_key
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.config import settings
from app.database import count_active_tasks_by_model, get_daily_cost_totals, DB_PATH
from app.volcano_api import volcano_api

router = APIRouter()


class SeedanceSettingsUpdate(BaseModel):
    url: str
    key: str | None = None


def _masked_key_hint(value: str) -> str:
    if not value or value == "[ENCRYPTION_KEY]":
        return "未配置"
    if len(value) <= 8:
        return "已配置"
    return f"已配置（…{value[-4:]}）"


@router.get("/api/settings/seedance")
async def get_seedance_settings():
    """返回可编辑配置，永不返回 API Key 原文。"""
    configured = bool(settings.SEEDANCE20_KEY and settings.SEEDANCE20_KEY != "[ENCRYPTION_KEY]")
    return {
        "url": settings.SEEDANCE20_URL,
        "key_configured": configured,
        "key_hint": _masked_key_hint(settings.SEEDANCE20_KEY),
    }


@router.put("/api/settings/seedance")
async def update_seedance_settings(payload: SeedanceSettingsUpdate):
    """持久化并热更新 Microflow URL/Key。Key 留空时保持原值。"""
    url = (payload.url or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL 必须是有效的 http:// 或 https:// 地址")
    if parsed.query or parsed.fragment:
        raise HTTPException(status_code=400, detail="URL 不能包含查询参数或片段")

    new_key = (payload.key or "").strip()
    if new_key and len(new_key) < 8:
        raise HTTPException(status_code=400, detail="API Key 长度异常，请检查后重新填写")

    env_path = Path(".env").resolve()
    if not env_path.exists():
        env_path.touch()
    try:
        set_key(str(env_path), "SEEDANCE20_URL", url, quote_mode="never")
        if new_key:
            set_key(str(env_path), "SEEDANCE20_KEY", new_key, quote_mode="never")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {type(exc).__name__}") from exc

    # 热更新当前进程；后续任务立即使用新配置，无需手工重启。
    settings.SEEDANCE20_URL = url
    volcano_api.seedance20_url = url
    if new_key:
        settings.SEEDANCE20_KEY = new_key
        volcano_api.seedance20_key = new_key

    configured = bool(settings.SEEDANCE20_KEY and settings.SEEDANCE20_KEY != "[ENCRYPTION_KEY]")
    for model in settings.MODELS.values():
        model["available"] = bool(url and configured and model.get("id"))

    return {
        "success": True,
        "url": url,
        "key_configured": configured,
        "key_hint": _masked_key_hint(settings.SEEDANCE20_KEY),
        "message": "配置已保存并立即生效",
    }


@router.get("/api/models")
async def get_models():
    """获取可用模型列表及其配置"""
    return JSONResponse(content=settings.MODELS)


@router.get("/api/system/capacity")
async def get_system_capacity():
    """查询各模型当前活跃任务数与并发上限"""
    result = {}
    for model_key, model_cfg in settings.MODELS.items():
        model_id = model_cfg["id"]
        limit = settings.MODEL_CONCURRENCY_LIMITS.get(model_key, 0)
        active = await count_active_tasks_by_model(model_id) if limit > 0 else 0
        result[model_key] = {
            "active": active,
            "limit": limit,
            "available": limit == 0 or active < limit,
        }
    return result


async def _check_command(command: str) -> dict:
    executable = shutil.which(command)
    if not executable:
        return {"status": "error", "message": f"{command} 未安装或不在 PATH 中"}
    try:
        proc = await asyncio.create_subprocess_exec(
            executable, "-version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
        first_line = stdout.decode("utf-8", errors="replace").splitlines()[0][:180]
        return {"status": "ok", "message": first_line, "path": executable}
    except Exception as exc:
        return {"status": "error", "message": f"执行失败: {type(exc).__name__}"}


async def _http_check(name: str, url: str, headers: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            response = await client.get(url, headers=headers)
        status = response.status_code
        if status in (401, 403):
            return {"name": name, "status": "error", "message": f"鉴权失败（HTTP {status}）"}
        if status >= 500:
            return {"name": name, "status": "warning", "message": f"服务暂时异常（HTTP {status}）"}
        return {"name": name, "status": "ok", "message": f"网络可达（HTTP {status}）"}
    except httpx.TimeoutException as exc:
        return {"name": name, "status": "warning", "message": f"连接超时: {type(exc).__name__}（可能是网络波动）"}
    except Exception as exc:
        # 不回传异常字符串，避免带查询参数的密钥出现在诊断结果中。
        return {"name": name, "status": "error", "message": f"连接失败: {type(exc).__name__}"}


@router.get("/api/diagnostics")
async def diagnostics():
    """只读配置体检；结果中不包含任何密钥值。"""
    checks = []
    py_ok = tuple(map(int, platform.python_version_tuple()[:2])) >= (3, 12)
    checks.append({
        "name": "Python",
        "status": "ok" if py_ok else "error",
        "message": f"Python {platform.python_version()}" + ("" if py_ok else "（需要 3.12+）"),
    })

    ffmpeg, ffprobe = await asyncio.gather(_check_command("ffmpeg"), _check_command("ffprobe"))
    checks.append({"name": "FFmpeg", **ffmpeg})
    checks.append({"name": "FFprobe", **ffprobe})

    try:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT 1") as cursor:
                await cursor.fetchone()
        checks.append({"name": "SQLite", "status": "ok", "message": f"数据库可读写: {DB_PATH}"})
    except Exception as exc:
        checks.append({"name": "SQLite", "status": "error", "message": f"数据库异常: {type(exc).__name__}"})

    key_ready = bool(settings.SEEDANCE20_KEY and settings.SEEDANCE20_KEY != "[ENCRYPTION_KEY]")
    if key_ready:
        microflow_job = _http_check(
            "Microflow API",
            f"{settings.SEEDANCE20_URL}/seedance/v1/videos/__diagnostic__",
            {"Authorization": f"Bearer {settings.SEEDANCE20_KEY}"},
        )
    else:
        microflow_job = asyncio.sleep(0, result={"name": "Microflow API", "status": "error", "message": "SEEDANCE20_KEY 未配置"})

    if settings.OSS_ENABLED:
        image_storage_job = asyncio.sleep(0, result={"name": "素材存储", "status": "ok", "message": "阿里云 OSS 已配置"})
    elif settings.IMGBB_ENABLED:
        image_storage_job = _http_check("ImgBB", "https://api.imgbb.com/")
    else:
        image_storage_job = asyncio.sleep(0, result={"name": "ImgBB", "status": "error", "message": "未配置 IMGBB_API_KEY，参考图片无法提交"})

    if settings.OSS_ENABLED:
        av_storage_job = asyncio.sleep(0, result={"name": "音视频临时存储", "status": "ok", "message": "使用阿里云 OSS"})
    elif settings.TEMPFILE_ENABLED:
        av_storage_job = _http_check("TempFile.org", "https://tempfile.org/api")
    else:
        av_storage_job = asyncio.sleep(0, result={"name": "TempFile.org", "status": "warning", "message": "已禁用，参考音频/视频不可用"})

    microflow, image_storage, av_storage = await asyncio.gather(
        microflow_job, image_storage_job, av_storage_job
    )
    if image_storage.get("name") == "ImgBB" and settings.IMGBB_ENABLED:
        image_storage["message"] += "；API Key 已配置"
    checks.extend([microflow, image_storage, av_storage])

    daily = await get_daily_cost_totals()
    counts = {
        "ok": sum(1 for item in checks if item["status"] == "ok"),
        "warning": sum(1 for item in checks if item["status"] == "warning"),
        "error": sum(1 for item in checks if item["status"] == "error"),
    }
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "summary": counts,
        "configuration": {
            "seedance_url": settings.SEEDANCE20_URL,
            "standard_model": settings.SEEDANCE20_STANDARD_MODEL_ID,
            "fast_model": settings.SEEDANCE20_MODEL_ID,
            "storage_mode": "OSS" if settings.OSS_ENABLED else "本地 + 临时托管",
            "per_task_limit_usd": settings.MAX_TASK_ESTIMATED_USD,
            "daily_limit_usd": settings.DAILY_BUDGET_USD,
            "today_actual_usd": daily["actual_usd"],
            "today_pending_estimated_usd": daily["pending_estimated_usd"],
        },
    }
