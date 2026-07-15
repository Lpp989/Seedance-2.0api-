# Seedance 2.0 AI 视频生成工作台

[![FastAPI](https://img.shields.io/badge/FastAPI-0.135.3-teal.svg?style=flat&logo=fastapi)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg?style=flat&logo=python)](https://www.python.org)

**中文版** | [English](./README.md)

一个基于 FastAPI、SQLite 和原生 Web 前端构建的单用户 Seedance 2.0 视频生成工作台。支持对话式创作、多模态参考素材、异步任务管理、费用保护、媒体库和本地部署。

## 功能

- Seedance 2.0 Standard / Fast 双模型切换。
- 文本生成视频，支持首帧、尾帧及图片、视频、音频参考素材。
- 支持 16:9、9:16、1:1、21:9、4:3、3:4 比例，4–15 秒时长及多档分辨率。
- 对话式工作流：新建、重命名、删除对话，加载历史消息并复用历史附件。
- 后台异步轮询：任务提交后持续查询状态，服务重启后可恢复活跃任务。
- 任务历史：查看生成状态、取消任务、播放和下载结果。
- 媒体库：统一管理上传及生成的图片、视频、音频，支持筛选、预览、下载、删除和分页。
- 自动提取视频信息与缩略图；浏览器端 FFmpeg 可辅助处理参考媒体。
- 创建任务前展示 Token 与美元费用估算，并提供单任务及每日预算上限。
- 配置诊断页：检查 API、模型、存储和费用保护配置。
- 单用户本地模式，无登录依赖，SQLite 保存对话、任务和媒体元数据。

## 存储模式

| 场景 | 图片参考 | 视频/音频参考 | 生成结果 |
|---|:---:|:---:|---|
| 配置阿里云 OSS | OSS | OSS | 下载到本地输出目录并登记媒体库 |
| 无 OSS + ImgBB/TempFile | ImgBB 临时链接 | TempFile.org 临时链接 | 下载到本地输出目录并登记媒体库 |
| 仅本地 | Base64 图片 | 不可用 | 下载到本地输出目录并登记媒体库 |

临时托管仅用于向上游生成服务提供可访问的参考素材 URL。请根据素材隐私要求选择是否启用第三方临时存储。

## 界面预览

![主界面](screenshot/main.png)

![任务历史](screenshot/history.png)

![媒体库](screenshot/media.png)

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

至少配置 Seedance 网关密钥：

```dotenv
SEEDANCE20_KEY=你的密钥
SEEDANCE20_URL=https://gateway.microflow.ai
VM_SEEDANCE_20=doubao-seedance-2-0-fast-260128
VM_SEEDANCE_20_STANDARD=doubao-seedance-2-0-260128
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
TEMPFILE_ENABLED=true
TEMPFILE_EXPIRY_HOURS=6

# 费用保护；设为 0 可关闭对应限制
MAX_TASK_ESTIMATED_USD=12.00
DAILY_BUDGET_USD=30.00
MICROFLOW_MIN_BILLABLE_TOKENS=0

# 并发与本地路径
LIMIT_SEEDANCE_20=10
SQLITE_DB_PATH=data/app.db
OUTPUT_DIR=outputs
```

也可以启动应用后进入“配置诊断”页面检查或更新 Seedance 连接配置。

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

```bash
$env:PYTHONPATH='.'; uv run --with pytest pytest -q  # Windows PowerShell
PYTHONPATH=. uv run --with pytest pytest -q          # macOS/Linux
```

## 项目结构

```text
app/
├── routers/          # 页面、对话、任务、媒体库和配置 API
├── static/           # 前端 CSS、JavaScript 及浏览器端 FFmpeg
├── template/         # Jinja2 页面模板
├── config.py         # 环境配置与模型能力
├── costs.py          # Token 费用估算
├── database.py       # SQLite 数据访问
├── oss_client.py     # OSS、本地及临时托管适配
├── task_worker.py    # 后台任务恢复与轮询
└── volcano_api.py    # Seedance 网关客户端
tests/                # 存储、接口和任务安全测试
main.py               # FastAPI 应用入口
```

运行数据默认保存在 `data/` 和 `outputs/`，`.env`、数据库、日志及生成文件已通过 `.gitignore` 排除。

## 注意事项

- 本项目默认仅面向本机单用户使用，不包含登录、权限隔离和公网部署安全加固。
- 将服务暴露到公网前，请自行增加身份认证、HTTPS、访问控制和限流。
- 生成费用及计费规则以上游服务实际账单为准。
- 请遵守所使用模型、存储服务及生成内容所在地的法律和平台规则。
