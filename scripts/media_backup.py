"""Encrypted local-media archive creation, verification and restore."""

from __future__ import annotations

import argparse
import tempfile
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from scripts.postgres_backup import decrypt_file, encrypt_file


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup = subparsers.add_parser("backup")
    backup.add_argument("--source", type=Path, required=True)
    backup.add_argument("--output-dir", type=Path, default=Path("backups/media"))
    restore = subparsers.add_parser("restore")
    restore.add_argument("backup", type=Path)
    restore.add_argument("--destination", type=Path)
    restore.add_argument("--verify-only", action="store_true")
    restore.add_argument("--confirm-restore", action="store_true")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="seedance-media-") as temp:
        archive = Path(temp) / "media.tar.gz"
        if args.command == "backup":
            if not args.source.is_dir():
                raise RuntimeError("media source directory does not exist")
            with tarfile.open(archive, "w:gz") as bundle:
                bundle.add(args.source, arcname="outputs", recursive=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            destination = args.output_dir / f"seedance-media-{timestamp}.tar.gz.enc"
            checksum = encrypt_file(archive, destination)
            print(f"backup={destination} plaintext_sha256={checksum} bytes={destination.stat().st_size}")
            return 0

        checksum = decrypt_file(args.backup, archive)
        with tarfile.open(archive, "r:gz") as bundle:
            members = bundle.getmembers()
            if any(member.name.startswith(("/", "\\")) or ".." in Path(member.name).parts for member in members):
                raise RuntimeError("media archive contains an unsafe path")
            if args.verify_only:
                print(f"verified={args.backup} plaintext_sha256={checksum} files={len(members)}")
                return 0
            if not args.destination or not args.confirm_restore:
                raise RuntimeError("restore requires --destination and --confirm-restore")
            args.destination.mkdir(parents=True, exist_ok=True)
            if any(args.destination.iterdir()):
                raise RuntimeError("restore destination must be empty")
            bundle.extractall(args.destination, filter="data")
        print(f"restored={args.backup} plaintext_sha256={checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
