"""
SD_Video — FastAPI 视频生成应用主程序（开源简化版：SQLite3 + 无登录）
"""
# 必须在所有 app.* 导入之前加载 .env，否则 os.getenv() 读不到值
from dotenv import load_dotenv
load_dotenv()

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import os
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from app.routers import router
from app.task_worker import background_poller
from app import database
from app.config import settings
from app.dailylogger import daily_logger

logger = daily_logger.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：初始化数据库，启动后台任务轮询器"""
    await database.init_db()
    
    # 确保本地输出目录存在
    for sub in ["videos", "thumbnails"]:
        path = Path(settings.OUTPUT_DIR) / sub
        path.mkdir(parents=True, exist_ok=True)

    # 无 OSS 时，上传的参考素材也存本地，提前建好目录
    if not settings.OSS_ENABLED:
        (Path(settings.OUTPUT_DIR) / "local_user" / "upload").mkdir(parents=True, exist_ok=True)
        
    poller = asyncio.create_task(background_poller())
    yield
    poller.cancel()
    try:
        await poller
    except asyncio.CancelledError:
        pass


# ===== FastAPI 应用初始化 =====
app = FastAPI(title="SD_Video", description="AI 视频生成工作台", lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """保证前端始终收到 JSON，同时在服务端保留完整堆栈。"""
    logger.exception("未处理的服务端异常: method=%s path=%s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "message": "服务器内部错误，请查看配置诊断或服务端日志。",
                "error_type": type(exc).__name__,
            }
        },
    )

# 挂载静态文件
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.mount("/outputs", StaticFiles(directory="outputs"), name="outputs")
if os.path.isdir("data"):
    app.mount("/data", StaticFiles(directory="data"), name="data")

# 引入路由模块
app.include_router(router)

# ===== 启动 =====
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8001, reload=True)
