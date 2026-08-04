# Operations, backup and incident policy

## Backups and recovery

- Run the provided systemd timer daily at 02:30. PostgreSQL custom-format dumps and media tar archives are encrypted with a separate AES-256-GCM key derived via scrypt.
- Retain 30 daily encrypted backups locally and copy them to a separate failure domain with equivalent encryption and immutability. The repository and the application containers are not backup destinations.
- Keep database and media backups from the same maintenance window together. Keep the current and previous credential-encryption keys with the recovery package.
- `scripts/postgres_backup.py restore ... --verify-only` and `scripts/media_backup.py restore ... --verify-only` authenticate archive integrity without changing services. Perform an isolated full restore at least quarterly and after schema/storage changes.
- Alert if the latest successful backup is older than 26 hours, restore verification fails, or free disk falls below 30%. At 15% free disk, stop new uploads and investigate; do not wait for the filesystem to fill.

## Media lifecycle

Active local objects live below `outputs/users/{user_id}/...`. UI deletion creates a tombstone; the Worker retries physical deletion with an expiring cleanup lease. Run `scripts/media_maintenance.py` weekly in dry-run mode. Missing active files are incidents; orphans require review and an encrypted backup before `--delete-orphans --confirm-delete`.

Third-party temporary hosting is disabled by default. If enabled after a privacy review, its published expiration must be shorter than the relevant data-retention period.

## Monitoring and alerts

Scrape `/metrics` over the private monitoring path using `METRICS_BEARER_TOKEN`. Dashboards must separate request/error/latency, PostgreSQL pool, Redis availability, task queue by state, Worker leases/outcomes/latency, provider label and storage writability. Alert payloads are deliberately minimal and must not be augmented with request bodies or headers downstream.

In Compose, Web metrics aggregate both Uvicorn processes through `PROMETHEUS_MULTIPROC_DIR`. The independent Worker exposes its own Prometheus endpoint at `worker:${WORKER_METRICS_PORT:-9100}` only on the private Compose network; it is not published by Nginx or to the host. Configure the monitoring collector on that network and require `seedance_worker_up == 1`. Network policy, rather than an application bearer token, protects this internal endpoint.

Minimum alerts: Web readiness failure (2 minutes), DB/Redis/storage down (1 minute), 5xx error ratio, queue age/backlog, repeated Worker retries, disk thresholds, backup age/failure, certificate expiry at 30/14/7 days, and alert-delivery failure.

Load `deploy/monitoring/seedance-alerts.yml` into Prometheus after adapting job labels and the Docker mountpoint to the host. The rules cover application, Worker, dependencies, queue/retry pressure, storage, baseline DB pool capacity, node-exporter CPU/memory/Docker disk, paired backup freshness and blackbox-exporter certificate expiry. The backup timer atomically publishes `/srv/seedance/monitoring/seedance_backup.prom`; configure node-exporter's textfile collector to read that directory. Alertmanager routes and receivers remain deployment secrets and must be tested before launch.

The application exports `seedance_storage_total_bytes`, `seedance_storage_free_bytes`, `seedance_storage_free_ratio` and `seedance_storage_writable`. Warn when `seedance_storage_free_ratio < 0.30` for 10 minutes and page at `< 0.15`; also monitor the host filesystem because a container-visible volume alone does not cover the Docker data root. Alert when `seedance_db_pool_checked_out` remains near the configured Web worker count multiplied by `DB_POOL_SIZE + DB_MAX_OVERFLOW`.

Compose uses Docker's `local` logging driver for every service, with 20 MiB per file and 30 rotated files. This bounds local container logs to roughly 600 MiB per service. The host must still monitor the Docker data root and forward or retain structured logs according to the deployment's compliance policy.

## TLS renewal and contacts

Use the host's ACME client. A typical deploy hook is `docker compose exec -T nginx nginx -s reload`; first run `nginx -t` against the renewed files. Monitor certificate expiry independently of the renewal job.

Before public launch, replace these external placeholders in the private operator copy:

- Primary on-call: **EXTERNAL INPUT REQUIRED**
- Secondary/on-call escalation: **EXTERNAL INPUT REQUIRED**
- Security/privacy contact: **EXTERNAL INPUT REQUIRED**
- DNS/registrar owner: **EXTERNAL INPUT REQUIRED**
- Cloud/provider support identifiers: **EXTERNAL INPUT REQUIRED**

Never put personal contact details, webhook tokens or provider keys in this repository.
