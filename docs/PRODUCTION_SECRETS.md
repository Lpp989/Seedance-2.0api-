# Production secret inventory

Keep populated secrets in a host secret manager or a root-readable environment file outside the repository. `.dockerignore` excludes every `.env*` file except committed examples, TLS material, keys, backups and runtime data.

| Secret | Consumer | Rotation / recovery rule |
|---|---|---|
| `POSTGRES_PASSWORD` | PostgreSQL and app connection URL | Unique to this deployment; rotate with a coordinated DB role password change. |
| `JWT_SECRET_KEY` | Web authentication | At least 32 random characters; rotation signs users out. |
| `ENCRYPTION_KEY` | Web/Worker credential decryption | Fernet key; use `scripts/rotate_encryption_key.py`, retain old versions in `ENCRYPTION_PREVIOUS_KEYS` until rows are re-encrypted. |
| `METRICS_BEARER_TOKEN` | Monitoring scraper | At least 24 random characters; rotate scraper and application together. |
| `ERROR_ALERT_WEBHOOK_URL` | Error alert sink | HTTPS only; treat embedded webhook tokens as secrets. |
| `BACKUP_ENCRYPTION_PASSPHRASE` | Host backup/restore tooling only | Separate from application keys; escrow and test quarterly. Never inject into Web or Worker. |
| TLS private key | Nginx only | Mount read-only from `TLS_CERT_DIR`; renewal automation must atomically replace and reload Nginx. |

User API keys are not deployment secrets: each user enters them in the authenticated settings page and the database stores only application-encrypted ciphertext. Do not restore a database without the matching current and previous encryption keys.

Generate values locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and generate Fernet keys with the command documented in `.env.example`. Never paste generated values into tickets, logs or command-line history.
