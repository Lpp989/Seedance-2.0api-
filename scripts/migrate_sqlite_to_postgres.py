"""Idempotently import the legacy SQLite business tables into PostgreSQL."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import load_settings
from app.db import DatabaseManager
from app.db.models import ChatMessage, Conversation, MediaLibraryItem, Task, User


TABLE_ORDER = ("conversations", "tasks", "chat_messages", "media_library")
ROLLBACK_ORDER = ("media_library", "chat_messages", "tasks", "conversations")
NAMESPACE = uuid.UUID("72f04c85-420f-4d0a-a9b8-225374d7bb2d")
MODEL_BY_TABLE = {
    "conversations": Conversation,
    "tasks": Task,
    "chat_messages": ChatMessage,
    "media_library": MediaLibraryItem,
}


def mapped_id(table: str, value: object | None) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return uuid.uuid5(NAMESPACE, f"{table}:{value}")


def parsed_time(value: object | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc)


def parsed_json(value: object | None, fallback: Any) -> Any:
    if value in (None, ""):
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed


def load_source(path: Path) -> tuple[dict[str, list[dict[str, Any]]], str]:
    if not path.is_file():
        raise RuntimeError(f"SQLite source does not exist: {path}")
    rows: dict[str, list[dict[str, Any]]] = {}
    digest = hashlib.sha256()
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        for table in TABLE_ORDER:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            table_rows = [dict(item) for item in connection.execute(f"SELECT * FROM {table} ORDER BY id")] if exists else []
            rows[table] = table_rows
            digest.update(table.encode("ascii"))
            for row in table_rows:
                digest.update(json.dumps(row, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8"))
    return rows, digest.hexdigest()


def convert_rows(source: dict[str, list[dict[str, Any]]], owner_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    converted: dict[str, list[dict[str, Any]]] = {table: [] for table in TABLE_ORDER}
    conversation_ids = {mapped_id("conversations", row["id"]) for row in source["conversations"]}
    task_ids = {mapped_id("tasks", row["id"]) for row in source["tasks"]}

    for row in source["conversations"]:
        converted["conversations"].append({
            "id": mapped_id("conversations", row["id"]), "user_id": owner_id,
            "title": str(row.get("title") or "新对话")[:200], "thumbnail_url": row.get("thumbnail_url"),
            "last_task_id": mapped_id("tasks", row.get("last_task_id")),
            "created_at": parsed_time(row.get("created_at")), "updated_at": parsed_time(row.get("updated_at")),
        })

    for row in source["tasks"]:
        raw_status = str(row.get("status") or "failed").casefold()
        status = {"completed": "succeeded", "cancelled": "canceled"}.get(raw_status, raw_status)
        error = row.get("error_message")
        if status in {"processing", "submitting", "queued", "running", "finalizing", "unknown"}:
            status, error = "failed", "迁移时任务尚未终态，需要人工核对上游账单和任务状态"
        if status not in {"succeeded", "failed", "canceled"}:
            status, error = "failed", "迁移时发现未知任务状态"
        conversation_id = mapped_id("conversations", row.get("conversation_id"))
        if conversation_id not in conversation_ids:
            conversation_id = None
        converted["tasks"].append({
            "id": mapped_id("tasks", row["id"]), "user_id": owner_id, "model": str(row.get("model") or "legacy")[:200],
            "prompt": row.get("prompt"), "input_path": row.get("input_path"), "credential_id": None,
            "provider_type": "legacy-microflow", "upstream_model": str(row.get("model") or "legacy")[:200],
            "upstream_task_id": row.get("volcano_task_id"), "provider_snapshot": {"migration": "legacy_sqlite"},
            "request_payload_redacted": {"migration": "legacy_sqlite"}, "response_payload_redacted": {},
            "mapping_id": None, "mapping_version": None, "status": status,
            "ratio": str(row.get("ratio") or "16:9")[:20], "duration": int(row.get("duration") or 5),
            "resolution": str(row.get("resolution") or "720p")[:20],
            "generate_audio": bool(row.get("generate_audio", 1)), "watermark": bool(row.get("watermark", 1)),
            "content_inputs": parsed_json(row.get("content_inputs"), []), "video_url": row.get("video_url"),
            "error_message": str(error)[:1000] if error else None, "conversation_id": conversation_id,
            "submission_key": str(row["submission_key"])[:128] if row.get("submission_key") else None,
            "request_fingerprint": str(row["request_fingerprint"])[:64] if row.get("request_fingerprint") else None,
            "finalization_lock": None, "finalization_started_at": None, "lease_owner": None, "lease_expires_at": None,
            "next_poll_at": None, "attempt_count": 0, "last_provider_error": None,
            "total_tokens": int(row.get("total_tokens") or 0),
            "estimated_cost_usd": float(row.get("estimated_cost_usd") or 0),
            "actual_cost_usd": float(row.get("actual_cost_usd") or 0),
            "usage_json": parsed_json(row.get("usage_json"), {}),
            "created_at": parsed_time(row.get("created_at")), "updated_at": parsed_time(row.get("updated_at")),
        })

    for row in source["chat_messages"]:
        conversation_id = mapped_id("conversations", row.get("conversation_id"))
        if conversation_id not in conversation_ids:
            raise RuntimeError(f"message {row['id']} references a missing conversation")
        task_id = mapped_id("tasks", row.get("task_id"))
        converted["chat_messages"].append({
            "id": mapped_id("chat_messages", row["id"]), "conversation_id": conversation_id,
            "user_id": owner_id, "role": row.get("role") if row.get("role") in {"user", "system"} else "system",
            "text": str(row.get("text") or ""), "attachments": parsed_json(row.get("attachments"), []),
            "task_id": task_id if task_id in task_ids else None, "video_url": row.get("video_url"),
            "created_at": parsed_time(row.get("created_at")),
        })

    generated_task_ids: set[uuid.UUID] = set()
    for row in source["media_library"]:
        conversation_id = mapped_id("conversations", row.get("conversation_id"))
        task_id = mapped_id("tasks", row.get("task_id"))
        source_type = row.get("source_type") if row.get("source_type") in {"uploaded", "generated"} else "uploaded"
        if source_type == "generated" and task_id:
            if task_id in generated_task_ids:
                raise RuntimeError(f"multiple generated media rows reference task {row.get('task_id')}")
            generated_task_ids.add(task_id)
        converted["media_library"].append({
            "id": mapped_id("media_library", row["id"]), "user_id": owner_id,
            "name": str(row.get("name") or "legacy-media")[:255],
            "file_type": row.get("file_type") if row.get("file_type") in {"image", "video", "audio"} else "video",
            "media_type": row.get("media_type"), "file_size": int(row.get("file_size") or 0),
            "storage_path": str(row.get("storage_path") or ""), "storage_backend": "local",
            "thumbnail_path": row.get("thumbnail_path"), "source_type": source_type,
            "task_id": task_id if task_id in task_ids else None,
            "conversation_id": conversation_id if conversation_id in conversation_ids else None,
            "width": row.get("width"), "height": row.get("height"), "duration": row.get("duration"),
            "metadata_json": parsed_json(row.get("metadata"), {}), "deleted_at": None,
            "cleanup_status": None, "cleanup_attempt_count": 0, "cleanup_next_attempt_at": None,
            "cleanup_last_error": None, "cleanup_lease_owner": None, "cleanup_lease_expires_at": None,
            "created_at": parsed_time(row.get("created_at")), "updated_at": parsed_time(row.get("updated_at")),
        })
    return converted


async def owner_for(manager: DatabaseManager, identifier: str) -> User:
    normalized = identifier.strip().casefold()
    async with manager.session_factory() as session:
        owner = await session.scalar(
            select(User).where((User.username_normalized == normalized) | (User.email_normalized == normalized))
        )
    if owner is None:
        raise RuntimeError("target owner does not exist; create and verify the PostgreSQL account first")
    return owner


def chunks(items: list[dict[str, Any]], size: int):
    for offset in range(0, len(items), size):
        yield items[offset:offset + size]


async def verify(manager: DatabaseManager, owner_id: uuid.UUID, ids: dict[str, list[str]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    async with manager.session_factory() as session:
        for table in TABLE_ORDER:
            model = MODEL_BY_TABLE[table]
            expected = [uuid.UUID(item) for item in ids.get(table, [])]
            statement = select(func.count(model.id)).where(model.user_id == owner_id)
            if expected:
                statement = statement.where(model.id.in_(expected))
            counts[table] = int(await session.scalar(statement) or 0)
            if counts[table] != len(expected):
                raise RuntimeError(f"verification failed for {table}: expected {len(expected)}, found {counts[table]}")
    return counts


async def migrate(args: argparse.Namespace) -> dict[str, Any]:
    source, checksum = load_source(args.sqlite)
    manager = DatabaseManager(load_settings(APP_ENV="test", DATABASE_URL=args.database_url, START_EMBEDDED_WORKER=False))
    try:
        owner = await owner_for(manager, args.owner)
        converted = convert_rows(source, owner.id)
        intended = {table: [str(row["id"]) for row in converted[table]] for table in TABLE_ORDER}
        report: dict[str, Any] = {
            "format": 1, "source": str(args.sqlite.resolve()), "source_sha256": checksum,
            "owner_id": str(owner.id), "source_counts": {table: len(source[table]) for table in TABLE_ORDER},
            "intended_ids": intended, "inserted_ids": {table: [] for table in TABLE_ORDER},
        }
        if args.dry_run:
            return report
        async with manager.session_factory() as session, session.begin():
            for table in TABLE_ORDER:
                model = MODEL_BY_TABLE[table]
                for batch in chunks(converted[table], args.batch_size):
                    if not batch:
                        continue
                    inserted = list(await session.scalars(
                        insert(model).values(batch).on_conflict_do_nothing(index_elements=["id"]).returning(model.id)
                    ))
                    report["inserted_ids"][table].extend(str(item) for item in inserted)
        report["verified_counts"] = await verify(manager, owner.id, intended)
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        temp_manifest = args.manifest.with_suffix(args.manifest.suffix + ".tmp")
        temp_manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        temp_manifest.replace(args.manifest)
        return report
    finally:
        await manager.dispose()


async def verify_manifest(args: argparse.Namespace) -> dict[str, Any]:
    payload = json.loads(args.verify_manifest.read_text(encoding="utf-8"))
    manager = DatabaseManager(load_settings(APP_ENV="test", DATABASE_URL=args.database_url, START_EMBEDDED_WORKER=False))
    try:
        counts = await verify(manager, uuid.UUID(payload["owner_id"]), payload["intended_ids"])
        return {"verified_counts": counts, "source_sha256": payload["source_sha256"]}
    finally:
        await manager.dispose()


async def rollback_manifest(args: argparse.Namespace) -> dict[str, int]:
    if not args.confirm_rollback:
        raise RuntimeError("rollback deletes imported rows; pass --confirm-rollback")
    payload = json.loads(args.rollback_manifest.read_text(encoding="utf-8"))
    owner_id = uuid.UUID(payload["owner_id"])
    manager = DatabaseManager(load_settings(APP_ENV="test", DATABASE_URL=args.database_url, START_EMBEDDED_WORKER=False))
    deleted_counts: dict[str, int] = {}
    try:
        async with manager.session_factory() as session, session.begin():
            for table in ROLLBACK_ORDER:
                model = MODEL_BY_TABLE[table]
                ids = [uuid.UUID(item) for item in payload["inserted_ids"].get(table, [])]
                if not ids:
                    deleted_counts[table] = 0
                    continue
                result = await session.execute(delete(model).where(model.user_id == owner_id, model.id.in_(ids)))
                deleted_counts[table] = int(result.rowcount or 0)
        return deleted_counts
    finally:
        await manager.dispose()


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--database-url", default="")
    mode = result.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sqlite", type=Path)
    mode.add_argument("--verify-manifest", type=Path)
    mode.add_argument("--rollback-manifest", type=Path)
    result.add_argument("--owner")
    result.add_argument("--batch-size", type=int, default=500, choices=range(1, 5001), metavar="1..5000")
    result.add_argument("--dry-run", action="store_true")
    result.add_argument("--manifest", type=Path, default=Path("data/sqlite-migration-manifest.json"))
    result.add_argument("--confirm-rollback", action="store_true")
    return result


def main() -> int:
    args = parser().parse_args()
    if not args.database_url.startswith("postgresql+asyncpg://"):
        raise RuntimeError("--database-url must use postgresql+asyncpg")
    if args.sqlite:
        if not args.owner:
            raise RuntimeError("--owner is required for SQLite import")
        report = asyncio.run(migrate(args))
    elif args.verify_manifest:
        report = asyncio.run(verify_manifest(args))
    else:
        report = asyncio.run(rollback_manifest(args))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
