from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.migrate_sqlite_to_postgres import convert_rows, load_source, mapped_id
from scripts.backup_status import render_metrics, write_atomic
from scripts.postgres_backup import decrypt_file, encrypt_file


class OperationsToolTests(unittest.TestCase):
    def test_backup_status_uses_oldest_member_of_latest_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            postgres, media = root / "postgres", root / "media"
            postgres.mkdir()
            media.mkdir()
            pg_archive, media_archive = postgres / "new.dump.enc", media / "new.tar.enc"
            pg_archive.write_bytes(b"pg")
            media_archive.write_bytes(b"media")
            os.utime(pg_archive, (2000, 2000))
            os.utime(media_archive, (1500, 1500))
            metrics = render_metrics(postgres, media)
            self.assertIn("seedance_backup_latest_success_timestamp_seconds 1500.000000", metrics)
            self.assertIn('seedance_backup_archive_count{kind="postgres"} 1', metrics)
            output = root / "collector" / "seedance_backup.prom"
            write_atomic(output, metrics)
            self.assertEqual(metrics, output.read_text(encoding="utf-8"))

    def test_compose_rotates_all_service_logs(self) -> None:
        compose = (Path(__file__).parents[1] / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("driver: local", compose)
        self.assertIn('max-size: "20m"', compose)
        self.assertIn('max-file: "30"', compose)
        self.assertIn("PROMETHEUS_MULTIPROC_DIR: /tmp/prometheus", compose)
        self.assertIn('"${WORKER_METRICS_PORT:-9100}"', compose)
        # web and worker both inherit the x-app entry; four other services declare it directly.
        self.assertEqual(5, compose.count("logging: *default-logging"))

    def test_backup_encryption_round_trip_and_authentication(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, encrypted, restored = root / "source.dump", root / "backup.enc", root / "restored.dump"
            source.write_bytes(os.urandom(2 * 1024 * 1024 + 17))
            with patch.dict(os.environ, {"BACKUP_ENCRYPTION_PASSPHRASE": "test-backup-passphrase-that-is-long-enough"}):
                checksum = encrypt_file(source, encrypted)
                self.assertEqual(checksum, decrypt_file(encrypted, restored))
            self.assertEqual(source.read_bytes(), restored.read_bytes())
            self.assertNotIn(source.read_bytes()[:64], encrypted.read_bytes())

    def test_legacy_conversion_is_deterministic_and_drops_raw_provider_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.executescript(
                "CREATE TABLE conversations(id TEXT,user_id TEXT,title TEXT,thumbnail_url TEXT,last_task_id TEXT,created_at TEXT,updated_at TEXT);"
                "CREATE TABLE tasks(id TEXT,user_id TEXT,model TEXT,prompt TEXT,input_path TEXT,volcano_task_id TEXT,status TEXT,ratio TEXT,duration INTEGER,generate_audio INTEGER,watermark INTEGER,content_inputs TEXT,video_url TEXT,error_message TEXT,conversation_id TEXT,api_request_raw TEXT,api_response_raw TEXT,created_at TEXT,updated_at TEXT);"
                "CREATE TABLE chat_messages(id TEXT,conversation_id TEXT,user_id TEXT,role TEXT,text TEXT,attachments TEXT,task_id TEXT,video_url TEXT,created_at TEXT);"
                "CREATE TABLE media_library(id TEXT,user_id TEXT,name TEXT,file_type TEXT,media_type TEXT,file_size INTEGER,storage_path TEXT,thumbnail_path TEXT,source_type TEXT,task_id TEXT,conversation_id TEXT,width INTEGER,height INTEGER,duration INTEGER,metadata TEXT,created_at TEXT,updated_at TEXT);"
            )
            values = (
                "legacy-task", "local", "model", "prompt", None, "upstream", "running", "16:9", 5, 1, 1,
                "[]", None, None, None, '{"api_key":"plaintext"}', '{"secret":"plaintext"}',
                "2026-08-03T00:00:00+00:00", "2026-08-03T00:00:00+00:00",
            )
            connection.execute(f"INSERT INTO tasks VALUES ({','.join('?' for _ in values)})", values)
            connection.commit()
            connection.close()
            source, checksum = load_source(path)
            converted = convert_rows(source, uuid.uuid4())
            task = converted["tasks"][0]
            self.assertEqual(mapped_id("tasks", "legacy-task"), task["id"])
            self.assertEqual("failed", task["status"])
            self.assertEqual({"migration": "legacy_sqlite"}, task["request_payload_redacted"])
            self.assertNotIn("plaintext", str(task))
            self.assertEqual(64, len(checksum))
