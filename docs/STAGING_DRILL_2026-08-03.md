# Staging migration and recovery drill — 2026-08-03

Operator: Codex. Environment: local isolated PostgreSQL container, real Redis container, temporary SQLite/media fixture, fake/non-billing data only. No upstream video request was submitted.

## Timeline and evidence

| Exercise | Result | Measured evidence |
|---|---|---|
| Alembic empty database bootstrap | Pass | `0001` through `0008_media_storage_backend` applied transactionally. |
| SQLite dry-run | Pass | Source SHA-256 `b0add4e…feab`; conversation/task/message/media counts all 1. |
| Batched import (`batch-size=2`) | Pass | Four intended IDs inserted and owner-scoped verification returned 1/1/1/1; raw provider payload sentinel count was 0. |
| Manifest rollback | Pass | Exactly 1 row per business table removed; post-rollback counts were 0/0/0/0. |
| Re-import and idempotency | Pass | Re-import inserted four rows; immediate repeat inserted zero and still verified all intended IDs. Migration/rollback/re-import command group: 8.0 s. |
| Media inventory | Pass | No missing active object, orphan or invalid database path before cutover. |
| Encrypted PostgreSQL backup | Pass | AES-GCM archive 37,754 bytes; authentication checksum stable; command group 3.1 s. |
| PostgreSQL restore | Pass | Restored to independent `seedance_p10_restore`; Alembic head and users/conversation/task/message/media counts were `1|1|1|1|1`. |
| Encrypted media backup/restore | Pass | Archive authenticated; restored PNG SHA-256 equals source: `431ced…5460`; command group 2.1 s. |
| Nginx TLS/proxy | Pass | Nginx 1.30.4 `nginx -t` succeeded; HTTPS returned 200 with HSTS, nosniff, strict referrer and DENY frame headers. Temporary containers/network were removed. |
| Staging load | Pass | 110 requests, 0 errors, 40.44 req/s; worst P95 606.87 ms under 2,000 ms gate. Login/list/upload/task-poll all covered. |
| Application image | Pass | Multi-stage Python 3.12.13 image runs as UID/GID 10001; Alembic/Uvicorn shebangs resolve under `/app/.venv`; FFmpeg and all libav packages are 8.1.2. Final digest prefix `6073f5f72630`; Docker Scout 0 Critical/0 High/Medium/Low; `.env*`, tests, docs and deployment files are absent from the runtime context. |
| Infrastructure images | Pass | PostgreSQL `6d2de3b9c6f1`, Redis `6ab0b6e73817` and Nginx `97d490c12ba5` all scanned at 0 Critical/0 High. PostgreSQL 16.14 initialization, SQL and privilege drop were exercised after replacing its otherwise unused Go-built `gosu` helper with `su-exec`. |
| Full Compose stack | Pass | PostgreSQL, Redis, Web, independent Worker and Nginx all healthy; one-shot media initializer made the persistent volume UID 10001. HTTPS readiness/help/FAQ returned 200; protected Web metrics returned 200 with token and 401 without; two Uvicorn processes aggregated metrics; private Worker `:9100` returned `seedance_worker_up=1`; every service used `local/20m/30` log rotation. |
| Regression matrix | Pass | Ruff and configured 40-file mypy passed; dependency/static/secret gates and HTTPS DAST passed; real PostgreSQL/Redis suite 75 passed, 1 default E2E skip and 53 subtests; JS 1 passed; Playwright fake-provider E2E 1 passed. |

## Capacity baseline

Use two Web processes, `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20`, one Worker replica and batch size 10 for the first canary. The drill is correctness-oriented and small; production scaling requires monitoring checked-out connections, request P95, task queue age and provider-specific concurrency.

## Rollback decision

The data rollback, restore and full-stack procedures met the offline staging gate. Production cutover remains externally blocked on a real domain/CA certificate, production secrets/alert destination, named on-call contacts, a production change window with the legacy data plane, named canary accounts/observation duration, and explicit authorization for any real-provider smoke. Until those are supplied, keep registration closed and use only fake/non-billing staging tasks.
