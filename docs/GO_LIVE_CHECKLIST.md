# Production go-live checklist

Record operator, UTC time and evidence for every item. `[x]` below means offline implementation evidence exists; production-only lines remain blocked until the deployment owner supplies external infrastructure.

## Build and security

- [x] Repository builds from `uv.lock`; application image is multi-stage and runs as UID/GID 10001.
- [x] Compose has PostgreSQL, Redis, Web, Worker and Nginx health checks with persistent database/Redis/media volumes.
- [x] Offline unit/integration/E2E/security/DAST suites pass and no high-severity dependency/static/secret issue is open.
- [x] Exact application, PostgreSQL, Redis and Nginx image tags were scanned at 0 Critical/0 High in staging.
- [ ] Production DNS, CA certificate and renewal alarm verified. **External: domain/certificate required.**
- [ ] Production alert webhook and named on-call contacts tested. **External: webhook/contact owner required.**

## Freeze, backup and migration

- [x] `WRITE_FREEZE_ENABLED` provides a tested 503 write freeze while health/read-only access remains available.
- [ ] Operator enabled freeze on the old production service and stopped all old Workers. Evidence: ____
- [ ] SQLite, media and environment/secret inventory captured; encrypted PG/media pre-cutover backups verified. Evidence: ____
- [x] SQLite importer dry-run, batched import, checksum verification, manifest rollback and idempotent re-import are implemented and exercised in staging.
- [ ] Production record counts, foreign keys, user ownership, task terminal states and media paths signed off. Evidence: ____

## Canary and opening

- [x] Registration flag defaults closed in the production example and rejects API registration when disabled.
- [x] Offline Playwright staging completed a full fake-provider submit → Worker → media → logout cycle without an upstream request.
- [ ] Administrator plus named canary accounts completed one non-billing/fake task cycle. Evidence: ____
- [ ] Two API configurations, cross-user isolation, Worker restart recovery, media download and logout verified. Evidence: ____
- [ ] Monitoring observed for the agreed window with no unresolved error/backlog/backup alert. Evidence: ____
- [ ] Product owner authorized `REGISTRATION_ENABLED=true`. Approver/time: ____

## Rollback readiness

- [x] Exact inserted-row manifest rollback and encrypted PostgreSQL/media restore tools exist.
- [ ] Traffic switch-back command, old release image/tag and recovery owner confirmed. Evidence: ____
- [ ] Tasks created during the cutover window reconciled against upstream billing before retry. Evidence: ____
