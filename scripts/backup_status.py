"""Publish paired encrypted-backup freshness for a node-exporter textfile collector."""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path


def encrypted_archives(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted((item for item in directory.glob("*.enc") if item.is_file()), key=lambda item: item.stat().st_mtime)


def render_metrics(postgres_dir: Path, media_dir: Path) -> str:
    postgres = encrypted_archives(postgres_dir)
    media = encrypted_archives(media_dir)
    paired_timestamp = min(postgres[-1].stat().st_mtime, media[-1].stat().st_mtime) if postgres and media else 0
    return "\n".join(
        (
            "# HELP seedance_backup_latest_success_timestamp_seconds Oldest timestamp in the latest database/media backup pair.",
            "# TYPE seedance_backup_latest_success_timestamp_seconds gauge",
            f"seedance_backup_latest_success_timestamp_seconds {paired_timestamp:.6f}",
            "# HELP seedance_backup_archive_count Encrypted archives currently retained by kind.",
            "# TYPE seedance_backup_archive_count gauge",
            f'seedance_backup_archive_count{{kind="postgres"}} {len(postgres)}',
            f'seedance_backup_archive_count{{kind="media"}} {len(media)}',
            "",
        )
    )


def write_atomic(output: Path, content: str) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--postgres-dir", type=Path, required=True)
    parser.add_argument("--media-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_atomic(args.output, render_metrics(args.postgres_dir, args.media_dir))
    print(f"backup_status={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
