# Seedance 2.0 AI 视频生成工作台

[![FastAPI](https://img.shields.io/badge/FastAPI-0.135.3-teal.svg?style=flat&logo=fastapi)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg?style=flat&logo=python)](https://www.python.org)

**中文版** | [English](./README.md)

公网部署与安全资料：[部署手册](docs/DEPLOYMENT.md)、[运维手册](docs/OPERATIONS.md)、
[上线检查单](docs/GO_LIVE_CHECKLIST.md)、[隐私政策基线](docs/PRIVACY.md)、[内容规则](docs/CONTENT_POLICY.md)
和 [数据删除流程](docs/DATA_DELETION.md)。运行中的产品在 `/help` 提供用户指南、在 `/faq` 提供常见问题。
离线安全门禁命令：`uv run python scripts/security_scan.py`。

一个基于 FastAPI、PostgreSQL、Redis、独立 Worker 和原生 Web 前端构建的多用户 AI 视频工作台。支持每用户加密 API 凭据、严格租户隔离、可审计媒体处理和可恢复的公网部署。

## 功能

- Seedance 2.0 Standard / Fast 双模型切换。
- 文本生成视频，支持首帧、尾帧及图片、视频、音频参考素材。
- 支持 16:9、9:16、1:1、21:9、4:3、3:4 比例，4–15 秒时长及多档分辨率。
- 对话式工作流：新建、重命名、删除对话，加载历史消息并复用历史附件。
- 独立 Worker 通过租约轮询任务，支持崩溃恢复和结果幂等入库。
- 任务历史：查看生成状态、取消任务、播放和下载结果。
- 媒体库：统一管理上传及生成的图片、视频、音频，支持筛选、预览、下载、删除和分页。
- 自动提取视频信息与缩略图；浏览器端 FFmpeg 可辅助处理参考媒体。
- BYOK 多凭据/模型选择、任务级适配器快照和显式收费确认。
- 注册登录、HttpOnly 会话轮换、管理员界面、分布式限流、监控指标和结构化脱敏日志。
- 生产数据面统一使用 PostgreSQL；SQLite 只作为旧版本迁移源保留。

## 存储模式

| 场景 | 图片参考 | 视频/音频参考 | 生成结果 |
|---|:---:|:---:|---|
| 配置阿里云 OSS | OSS | OSS | 下载到本地输出目录并登记媒体库 |
| 无 OSS + ImgBB/TempFile | ImgBB 临时链接 | TempFile.org 临时链接 | 下载到本地输出目录并登记媒体库 |
| 仅本地 | Base64 图片 | 不可用 | 下载到本地输出目录并登记媒体库 |

临时托管默认关闭；启用后，生成器会明确显示第三方处理隐私提示。上传采用流式临时文件、真实 MIME/解码校验和服务端对象键；图片、音频、视频默认上限分别为 20/50/200 MB。媒体下载必须通过已认证的媒体接口，删除先进入可审计 tombstone，再由 Worker 重试清理物理对象。

## 快速开始

### 环境要求

- Python 3.12+
- 推荐安装 [uv](https://docs.astral.sh/uv/)
- FFmpeg（用于服务端视频信息与缩略图提取）

### 安装

```bash
git clone https://github.com/Lpp989/Seedance-2.0api-.git
cd Seedance-2.0api-
uv sync
```

也可以使用虚拟环境和 pip：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -e .
```

### 配置

复制 `.env.example` 为 `.env`：

```bash
# Windows PowerShell
Copy-Item .env.example .env

# macOS/Linux
cp .env.example .env
```

本地开发至少配置 PostgreSQL、Redis 和应用密钥；Provider API Key 由用户登录后在设置页保存，生产环境不使用全局业务密钥：

```dotenv
DATABASE_URL=postgresql+asyncpg://seedance@127.0.0.1:5432/seedance
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET_KEY=请替换为至少32位随机字符
ENCRYPTION_KEY=请替换为Fernet密钥
START_EMBEDDED_WORKER=false
```

可选配置：

```dotenv
# 阿里云 OSS
OSS_KEY_ID=
OSS_ACCESSKEY=
OSS_BUCKET_NAME=
OSS_ENDPOINT=oss-cn-shanghai.aliyuncs.com
OSS_URI=your-bucket.oss-cn-shanghai.aliyuncs.com

# 无 OSS 时的临时素材托管
IMGBB_API_KEY=
IMGBB_EXPIRATION=3600
TEMPFILE_ENABLED=false
TEMPFILE_EXPIRY_HOURS=6

# 上传安全上限（只能从默认公网硬上限向下调整）
MAX_IMAGE_UPLOAD_MB=20
MAX_AUDIO_UPLOAD_MB=50
MAX_VIDEO_UPLOAD_MB=200
MAX_IMAGE_PIXELS=40000000
MAX_VIDEO_DURATION_SECONDS=600

# 数据库/Worker 容量基线
DB_POOL_SIZE=10
DB_MAX_OVERFLOW=20
WORKER_BATCH_SIZE=10
OUTPUT_DIR=outputs
```

先执行 `uv run alembic upgrade head`，再分别启动 Web 和 `uv run python worker_main.py`。登录后在设置页创建凭据和模型；生产部署按 `compose.yaml` 与 `docs/DEPLOYMENT.md` 执行。

### 启动

```bash
uv run python main.py
```

或：

```bash
uv run uvicorn main:app --host 127.0.0.1 --port 8001 --reload
```

访问 `http://127.0.0.1:8001`。FastAPI 接口文档位于 `http://127.0.0.1:8001/docs`。

## 测试

首次运行先安装锁文件中的开发依赖组。默认测试会加载确定性的测试配置并拒绝外部 TCP
连接；Provider 和存储测试必须使用进程内 fake 或 `httpx.MockTransport`。

```bash
uv sync --group dev

# Windows PowerShell
$env:PYTHONPATH='.'
uv run ruff check .
uv run mypy
uv run python -m pytest -q
uv run pytest --cov=app --cov=main --cov-report=term-missing -q

# macOS/Linux
PYTHONPATH=. uv run ruff check .
PYTHONPATH=. uv run mypy
PYTHONPATH=. uv run python -m pytest -q
```

升级前冻结的接口清单位于 [`docs/API_ENDPOINT_BASELINE.md`](docs/API_ENDPOINT_BASELINE.md)。

### PostgreSQL 迁移开发

生产 Schema 统一使用 Alembic，Web 启动时不会隐式改表。将 `DATABASE_URL` 指向
PostgreSQL 后执行：

```bash
uv run alembic upgrade head
uv run alembic check
uv run alembic downgrade -1
```

`/health/live` 只检查 Web 进程；`/health/ready` 检查 PostgreSQL、Redis 和可写存储。

## 项目结构

```text
app/
├── api/              # 认证后的多租户 API
├── db/               # SQLAlchemy 模型、仓储和异步会话
├── providers/        # 内置、兼容、声明式和 fake Provider
├── static/           # 前端 CSS、JavaScript 及浏览器端 FFmpeg
├── template/         # Jinja2 页面模板
├── config.py         # 配置校验与生产 fail-fast
└── worker.py         # 租约、重试、幂等最终化和清理
migrations/           # Alembic 生产 Schema 历史
scripts/              # 迁移、备份恢复、DAST、安全和负载工具
deploy/               # Nginx、生产环境示例和 systemd 备份定时器
tests/                # 单元、集成、安全、Worker 和 Playwright E2E
```

运行数据默认保存在 `data/` 和 `outputs/`，`.env`、数据库、日志及生成文件已通过 `.gitignore` 排除。

## 注意事项

- 生产注册必须保持关闭，直到灰度检查表签字；公网流量必须经过仓库提供的 TLS Nginx 配置。
- 真实上游 smoke 可能收费，必须单独授权；默认测试完全离线并使用 fake Provider。
- 生成费用及计费规则以上游服务实际账单为准。
- 请遵守所使用模型、存储服务及生成内容所在地的法律和平台规则。
