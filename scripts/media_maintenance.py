"""Inventory missing and orphaned local media; deletion is opt-in and exact."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.config import load_settings
from app.db import DatabaseManager
from app.db.models import MediaLibraryItem
from app.media_security import safe_storage_path


async def inventory(database_url: str, output_dir: Path) -> dict[str, list[str]]:
    settings = load_settings(
        APP_ENV="test", DATABASE_URL=database_url, OUTPUT_DIR=str(output_dir), START_EMBEDDED_WORKER=False
    )
    manager = DatabaseManager(settings)
    try:
        async with manager.session_factory() as session:
            items = list(await session.scalars(select(MediaLibraryItem)))
        referenced: set[Path] = set()
        active: set[Path] = set()
        invalid: list[str] = []
        for item in items:
            if item.storage_backend != "local":
                continue
            for value in (item.storage_path, item.thumbnail_path):
                if not value:
                    continue
                try:
                    path = safe_storage_path(settings, value).resolve()
                except ValueError:
                    invalid.append(str(value))
                    continue
                referenced.add(path)
                if item.deleted_at is None:
                    active.add(path)
        root = output_dir.resolve()
        actual = {
            path.resolve() for path in root.rglob("*")
            if path.is_file() and not path.name.startswith(".readiness") and "tmp" not in path.relative_to(root).parts
        } if root.is_dir() else set()
        return {
            "missing_active": sorted(str(path.relative_to(root)).replace("\\", "/") for path in active if not path.is_file()),
            "orphan_files": sorted(str(path.relative_to(root)).replace("\\", "/") for path in actual - referenced),
            "invalid_database_paths": sorted(invalid),
        }
    finally:
        await manager.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--delete-orphans", action="store_true")
    parser.add_argument("--confirm-delete", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(inventory(args.database_url, args.output_dir))
    if args.delete_orphans:
        if not args.confirm_delete:
            raise RuntimeError("orphan deletion is irreversible; pass --confirm-delete")
        root = args.output_dir.resolve()
        for relative in report["orphan_files"]:
            target = (root / relative).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise RuntimeError(f"refusing unsafe orphan path: {relative}")
            target.unlink()
        report["deleted_orphans"] = report["orphan_files"]
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 1 if report["missing_active"] or report["invalid_database_paths"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
