# Seedance 2.0 AI Video Generation Workbench

[![FastAPI](https://img.shields.io/badge/FastAPI-0.135.3-teal.svg?style=flat&logo=fastapi)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg?style=flat&logo=python)](https://www.python.org)

[中文版](./README_CN.md) | **English**

Production references: [deployment runbook](docs/DEPLOYMENT.md), [operations policy](docs/OPERATIONS.md),
[go-live checklist](docs/GO_LIVE_CHECKLIST.md), [privacy baseline](docs/PRIVACY.md), [content policy](docs/CONTENT_POLICY.md),
and [data deletion procedure](docs/DATA_DELETION.md). The running product exposes its user guide at `/help` and FAQ at
`/faq`. Run the offline security gate with `uv run python scripts/security_scan.py`.

A self-hosted, multi-user AI video workbench built with FastAPI, PostgreSQL, Redis, an independent Worker, and a lightweight web frontend. It provides encrypted per-user provider credentials, strict tenant isolation, audited media handling, and production deployment assets.

## Features

- Switch between Seedance 2.0 Standard and Fast models.
- Text-to-video with first frame, last frame, image, video, and audio references.
- Six aspect ratios, durations from 4 to 15 seconds, and model-specific resolution options.
- Conversation workflow with create, rename, delete, history loading, and attachment reuse.
- Independent Worker leases with crash recovery and idempotent result finalization.
- Task history with status tracking, cancellation, playback, and downloads.
- Unified media library for uploaded and generated images, videos, and audio, including filters, preview, download, deletion, and pagination.
- Automatic video metadata and thumbnail extraction; browser-side FFmpeg support for reference media processing.
- BYOK provider selection, immutable per-task provider snapshots, and explicit billing confirmation.
- Registration/login with rotating HttpOnly sessions, an administrator view, rate limits, metrics, and structured redacted logs.
- PostgreSQL is the production data plane; SQLite is supported only as a legacy migration source.

## Storage Modes

| Setup | Image references | Video/audio references | Generated results |
|---|:---:|:---:|---|
| Alibaba Cloud OSS configured | OSS | OSS | Downloaded locally and registered in the media library |
| No OSS, ImgBB/TempFile enabled | Temporary ImgBB URL | Temporary TempFile.org URL | Downloaded locally and registered in the media library |
| Local only | Base64 image | Unavailable | Downloaded locally and registered in the media library |

Temporary hosting is disabled by default; when enabled, the generator displays an explicit third-party processing notice. Uploads are streamed through temporary files, content-sniffed and decoded, and stored under server-generated keys. Default image/audio/video limits are 20/50/200 MB. Downloads require the authenticated media endpoint; deletion creates an audited tombstone and the Worker retries physical cleanup.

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

For local development, configure PostgreSQL/Redis and application secrets. Provider API keys are entered per user after login and are never global production environment variables:

```dotenv
DATABASE_URL=postgresql+asyncpg://seedance@127.0.0.1:5432/seedance
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET_KEY=replace-with-at-least-32-random-characters
ENCRYPTION_KEY=replace-with-a-generated-fernet-key
START_EMBEDDED_WORKER=false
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
TEMPFILE_ENABLED=false
TEMPFILE_EXPIRY_HOURS=6

# Upload safety ceilings (deployments may only lower these defaults)
MAX_IMAGE_UPLOAD_MB=20
MAX_AUDIO_UPLOAD_MB=50
MAX_VIDEO_UPLOAD_MB=200
MAX_IMAGE_PIXELS=40000000
MAX_VIDEO_DURATION_SECONDS=600

# Database/worker capacity baseline
DB_POOL_SIZE=10
DB_MAX_OVERFLOW=20
WORKER_BATCH_SIZE=10
OUTPUT_DIR=outputs
```

Run `uv run alembic upgrade head`, start Web and `uv run python worker_main.py`, then create credentials/models from the authenticated settings page. Production operators should use `compose.yaml` and `docs/DEPLOYMENT.md`.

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

Install the locked development dependency group once. The default suite loads
deterministic test settings and rejects external TCP connections; provider and
storage tests must use an in-process fake or `httpx.MockTransport`.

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

The frozen pre-upgrade endpoint inventory is in
[`docs/API_ENDPOINT_BASELINE.md`](docs/API_ENDPOINT_BASELINE.md).

### PostgreSQL migration development

Production schema changes use Alembic and are never applied implicitly at web
startup. With `DATABASE_URL` pointing at PostgreSQL:

```bash
uv run alembic upgrade head
uv run alembic check
uv run alembic downgrade -1
```

`/health/live` checks only the web process. `/health/ready` checks PostgreSQL,
Redis, and writable storage.

## Project Structure

```text
app/
├── api/              # Authenticated multi-tenant API routers
├── db/               # SQLAlchemy models, repositories, and async sessions
├── providers/        # Built-in, compatible, declarative, and fake providers
├── static/           # Frontend CSS, JavaScript, and browser FFmpeg
├── template/         # Jinja2 page templates
├── config.py         # Validated environment and production fail-fast rules
└── worker.py         # PostgreSQL leases, retries, finalization, and cleanup
migrations/           # Alembic production schema history
scripts/              # Migration, backup, restore, DAST, security, and load tools
deploy/               # Nginx, production env example, and systemd backup timer
tests/                # Unit, integration, security, Worker, and Playwright E2E tests
```

Runtime data is stored under `data/` and `outputs/` by default. `.env`, databases, logs, and generated files are excluded through `.gitignore`.

## Important Notes

- Keep production registration closed until the canary checklist is signed, and terminate public traffic at the supplied TLS Nginx configuration.
- Real upstream smoke tests require explicit approval because they can create billable work; default tests are offline and use fake providers.
- Cost estimates are informational; the upstream provider's final bill takes precedence.
- Follow the terms and applicable laws for all models, storage services, and generated content you use.
