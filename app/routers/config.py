import asyncio
import platform
import shutil
from datetime import datetime, timezone

from fastapi import APIRouter, Request

router = APIRouter()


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


@router.get("/api/diagnostics")
async def diagnostics(request: Request):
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

    database_ok, redis_ok = await asyncio.gather(request.app.state.database.ping(), request.app.state.redis.ping())
    checks.append({"name": "PostgreSQL", "status": "ok" if database_ok else "error", "message": "数据库连接正常" if database_ok else "数据库不可用"})
    checks.append({"name": "Redis", "status": "ok" if redis_ok else "error", "message": "Redis 连接正常" if redis_ok else "Redis 不可用"})
    configured = request.app.state.settings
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
            "storage_mode": "OSS" if configured.OSS_ENABLED else "本地私有存储",
            "billing_mode": "BYOK（费用由用户上游账户承担）",
        },
    }
