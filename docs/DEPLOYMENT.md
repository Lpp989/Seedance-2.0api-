# Production deployment runbook

This runbook assumes a Linux host with Docker Engine/Compose, a DNS name, a CA-issued certificate, and a host secret store. Production must use PostgreSQL and Redis; SQLite remains only as a migration source.

## 1. Prepare the host

1. Clone the repository to `/srv/seedance` and check out a reviewed release tag.
2. Copy `deploy/.env.production.example` to `/srv/seedance/secrets/production.env`, restrict it to the deployment account, and replace every placeholder. Keep `REGISTRATION_ENABLED=false` for migration and canary.
3. Place `fullchain.pem` and `privkey.pem` in `/srv/seedance/secrets/tls`, readable only by the deployment account. Set `ENV_FILE` and `TLS_CERT_DIR` in the Compose shell environment.
4. Store `BACKUP_ENCRYPTION_PASSPHRASE` separately in `/srv/seedance/secrets/backup.env`. It must not be injected into Web or Worker.
5. Provision firewall rules for 80/443 only. PostgreSQL, Redis and Web expose no host port in Compose.
6. Configure Prometheus on the private Compose network to scrape Web `/metrics` with its bearer token and `worker:${WORKER_METRICS_PORT:-9100}` without publishing the Worker port. Load `deploy/monitoring/seedance-alerts.yml`, node-exporter's textfile collector for `/srv/seedance/monitoring`, a TLS blackbox probe, and deployment-owned Alertmanager routes.

## 2. Build and initialize

```bash
export ENV_FILE=/srv/seedance/secrets/production.env
export TLS_CERT_DIR=/srv/seedance/secrets/tls
set -a; . "$ENV_FILE"; set +a
export DOMAIN=video.example.com
docker compose config --quiet
docker compose build --pull postgres web worker
docker compose up -d postgres redis
docker compose run --rm web alembic upgrade head
docker compose run --rm -it web python -m scripts.create_admin --username admin --email admin@example.com
docker compose up -d web worker nginx
docker compose ps
```

The administrator command reads the password interactively and never accepts it as an argument. Application startup never modifies the schema.

Before publishing an image, scan the exact locally built tags. The release gate is zero unresolved Critical or High findings:

```bash
docker scout cves local://seedance-app:$IMAGE_TAG --only-severity critical,high
docker scout cves local://seedance-postgres:16.14-p10 --only-severity critical,high
docker scout cves local://redis:7.4.9-alpine --only-severity critical,high
docker scout cves local://nginx:1.30.4-alpine --only-severity critical,high
```

The PostgreSQL image preserves the official 16.14 server/root filesystem and entrypoint but flattens the final runtime after replacing the Go-built privilege helper with Alpine `su-exec`. This removes an unused vulnerable Go runtime without changing the PostgreSQL data format. Re-run database initialization, SQL and image scans whenever its base digest changes.

## 3. Migrate legacy data

Freeze the old service first and retain its `.env`, SQLite database and media tree as read-only backups. Create the destination account, then run:

```bash
uv run python -m scripts.migrate_sqlite_to_postgres --sqlite data/app.db \
  --database-url "$DATABASE_URL" --owner legacy-owner --batch-size 500 --dry-run
uv run python -m scripts.migrate_sqlite_to_postgres --sqlite data/app.db \
  --database-url "$DATABASE_URL" --owner legacy-owner --batch-size 500 \
  --manifest data/sqlite-migration-manifest.json
uv run python -m scripts.migrate_sqlite_to_postgres \
  --verify-manifest data/sqlite-migration-manifest.json --database-url "$DATABASE_URL"
```

The importer preserves valid UUIDs, deterministically maps non-UUID legacy IDs, never imports raw provider request/response blobs, marks non-terminal legacy tasks failed for manual reconciliation, writes only missing primary keys, and records only rows inserted by that run in its rollback manifest. Rollback is explicit:

```bash
uv run python -m scripts.migrate_sqlite_to_postgres \
  --rollback-manifest data/sqlite-migration-manifest.json --database-url "$DATABASE_URL" --confirm-rollback
```

Run `scripts/media_maintenance.py` against the copied media root. Missing active objects block cutover. Review orphan output before any confirmed delete.

## 4. Validate and canary

1. Confirm `/health/ready` reports Web, database, Redis and storage healthy; scrape `/metrics` with its Bearer token.
2. Run `scripts/basic_dast.py --base-url https://staging.example.com --ca-file /path/to/ca.pem` against HTTPS, the full test matrix against staging services, and `scripts/load_test.py` with a staging-only account. Omit `--ca-file` when the endpoint chains to a public CA.
3. Keep registration closed. Allow the administrator and named test accounts only, submit a fake/staging non-billing task, and observe submit → Worker lease → result storage → media download for a complete cycle.
4. Check cross-user 404 behavior with two test accounts and two separate API configurations. Verify a stopped/restarted Worker recovers an expired lease without duplicate media.
5. After the observation window and signed checklist, set `REGISTRATION_ENABLED=true` and recreate Web containers. This does not restart Worker.

## 5. Rollback

Set `WRITE_FREEZE_ENABLED=true`, recreate Web, and stop Worker before taking the final backup. If cutover fails, preserve logs and the failed data plane, switch traffic to the old release, and restore the pre-cutover database/media pair. Never run old code against a schema it does not understand. Reconcile every task created during the window before allowing another upstream submission.

The tested baseline is two Web workers, a PostgreSQL pool of 10 plus 20 overflow connections per process, and one Worker replica with batch size 10. Scale only after observing DB checked-out connections, request P95, queue age and provider limits.
