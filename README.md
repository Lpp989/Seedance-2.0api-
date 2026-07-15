# Seedance 2.0 AI Video Generation Workbench

[![FastAPI](https://img.shields.io/badge/FastAPI-0.135.3-teal.svg?style=flat&logo=fastapi)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg?style=flat&logo=python)](https://www.python.org)

[中文版](./README_CN.md) | **English**

A self-hosted, single-user Seedance 2.0 video generation workbench built with FastAPI, SQLite, and a lightweight web frontend. It combines conversational creation, multimodal references, asynchronous task management, cost safeguards, and a unified media library.

## Features

- Switch between Seedance 2.0 Standard and Fast models.
- Text-to-video with first frame, last frame, image, video, and audio references.
- Six aspect ratios, durations from 4 to 15 seconds, and model-specific resolution options.
- Conversation workflow with create, rename, delete, history loading, and attachment reuse.
- Background polling with recovery of active tasks after a service restart.
- Task history with status tracking, cancellation, playback, and downloads.
- Unified media library for uploaded and generated images, videos, and audio, including filters, preview, download, deletion, and pagination.
- Automatic video metadata and thumbnail extraction; browser-side FFmpeg support for reference media processing.
- Token and USD cost estimates before submission, plus per-task and daily budget limits.
- Diagnostics page for API, model, storage, and cost-protection configuration.
- No login dependency; SQLite stores conversations, tasks, and media metadata locally.

## Storage Modes

| Setup | Image references | Video/audio references | Generated results |
|---|:---:|:---:|---|
| Alibaba Cloud OSS configured | OSS | OSS | Downloaded locally and registered in the media library |
| No OSS, ImgBB/TempFile enabled | Temporary ImgBB URL | Temporary TempFile.org URL | Downloaded locally and registered in the media library |
| Local only | Base64 image | Unavailable | Downloaded locally and registered in the media library |

Temporary hosting is used only to make reference assets reachable by the upstream generation service. Choose third-party storage according to the privacy requirements of your media.

## Screenshots

![Main interface](screenshot/main.png)

![Task history](screenshot/history.png)

![Media library](screenshot/media.png)

## Quick Start

### Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) recommended
- FFmpeg for server-side video metadata and thumbnail extraction

### Install

```bash
git clone https://github.com/Lpp989/Seedance-2.0api-.git
cd Seedance-2.0api-
uv sync
```

Alternatively, use a virtual environment and pip:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -e .
```

### Configure

Copy `.env.example` to `.env`:

```bash
# Windows PowerShell
Copy-Item .env.example .env

# macOS/Linux
cp .env.example .env
```

At minimum, configure the Seedance gateway key:

```dotenv
SEEDANCE20_KEY=your_key
SEEDANCE20_URL=https://gateway.microflow.ai
VM_SEEDANCE_20=doubao-seedance-2-0-fast-260128
VM_SEEDANCE_20_STANDARD=doubao-seedance-2-0-260128
```

Optional settings:

```dotenv
# Alibaba Cloud OSS
OSS_KEY_ID=
OSS_ACCESSKEY=
OSS_BUCKET_NAME=
OSS_ENDPOINT=oss-cn-shanghai.aliyuncs.com
OSS_URI=your-bucket.oss-cn-shanghai.aliyuncs.com

# Temporary reference hosting when OSS is unavailable
IMGBB_API_KEY=
IMGBB_EXPIRATION=3600
TEMPFILE_ENABLED=true
TEMPFILE_EXPIRY_HOURS=6

# Cost safeguards; set either value to 0 to disable that limit
MAX_TASK_ESTIMATED_USD=12.00
DAILY_BUDGET_USD=30.00
MICROFLOW_MIN_BILLABLE_TOKENS=0

# Concurrency and local paths
LIMIT_SEEDANCE_20=10
SQLITE_DB_PATH=data/app.db
OUTPUT_DIR=outputs
```

After startup, the Diagnostics page can verify or update the Seedance connection settings.

### Run

```bash
uv run python main.py
```

Or:

```bash
uv run uvicorn main:app --host 127.0.0.1 --port 8001 --reload
```

Open `http://127.0.0.1:8001`. FastAPI documentation is available at `http://127.0.0.1:8001/docs`.

## Tests

```bash
$env:PYTHONPATH='.'; uv run --with pytest pytest -q  # Windows PowerShell
PYTHONPATH=. uv run --with pytest pytest -q          # macOS/Linux
```

## Project Structure

```text
app/
├── routers/          # Page, conversation, task, media, and config APIs
├── static/           # Frontend CSS, JavaScript, and browser FFmpeg
├── template/         # Jinja2 page templates
├── config.py         # Environment settings and model capabilities
├── costs.py          # Token cost estimation
├── database.py       # SQLite data access
├── oss_client.py     # OSS, local, and temporary-hosting adapters
├── task_worker.py    # Background task recovery and polling
└── volcano_api.py    # Seedance gateway client
tests/                # Storage, API, and task-safety tests
main.py               # FastAPI application entry point
```

Runtime data is stored under `data/` and `outputs/` by default. `.env`, databases, logs, and generated files are excluded through `.gitignore`.

## Important Notes

- The project is designed for local, single-user use and does not include authentication, user isolation, or public deployment hardening.
- Add authentication, HTTPS, access controls, and rate limiting before exposing it to the internet.
- Cost estimates are informational; the upstream provider's final bill takes precedence.
- Follow the terms and applicable laws for all models, storage services, and generated content you use.
