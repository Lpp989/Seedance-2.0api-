"""Retention enforcement for encrypted backup files (dry-run by default)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--retention-days", type=int, default=30)
    parser.add_argument("--delete", action="store_true")
    parser.add_argument("--confirm-delete", action="store_true")
    args = parser.parse_args()
    cutoff = time.time() - args.retention_days * 86_400
    expired = sorted(
        path for path in args.directory.glob("*.enc") if path.is_file() and path.stat().st_mtime < cutoff
    ) if args.directory.is_dir() else []
    if args.delete and not args.confirm_delete:
        raise RuntimeError("retention deletion requires --confirm-delete")
    deleted: list[str] = []
    if args.delete:
        root = args.directory.resolve()
        for path in expired:
            target = path.resolve()
            if not target.is_relative_to(root):
                raise RuntimeError(f"unsafe backup path: {target}")
            target.unlink()
            deleted.append(path.name)
    print(json.dumps({"expired": [path.name for path in expired], "deleted": deleted}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
