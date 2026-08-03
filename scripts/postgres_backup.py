"""Encrypted PostgreSQL backup and restore with an optional Docker transport."""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


MAGIC = b"SDPG1"
CHUNK = 1024 * 1024


def passphrase() -> bytes:
    value = os.getenv("BACKUP_ENCRYPTION_PASSPHRASE", "")
    if len(value) < 24:
        raise RuntimeError("BACKUP_ENCRYPTION_PASSPHRASE must contain at least 24 characters")
    return value.encode("utf-8")


def derive_key(value: bytes, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(value)


def encrypt_file(source: Path, destination: Path) -> str:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    encryptor = Cipher(algorithms.AES(derive_key(passphrase(), salt)), modes.GCM(nonce)).encryptor()
    digest = hashlib.sha256()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as reader, destination.open("xb") as writer:
        writer.write(MAGIC + salt + nonce)
        while chunk := reader.read(CHUNK):
            digest.update(chunk)
            writer.write(encryptor.update(chunk))
        writer.write(encryptor.finalize())
        writer.write(encryptor.tag)
    return digest.hexdigest()


def decrypt_file(source: Path, destination: Path) -> str:
    size = source.stat().st_size
    if size < len(MAGIC) + 16 + 12 + 16:
        raise RuntimeError("backup is truncated")
    with source.open("rb") as reader:
        if reader.read(len(MAGIC)) != MAGIC:
            raise RuntimeError("backup format is invalid")
        salt, nonce = reader.read(16), reader.read(12)
        reader.seek(-16, os.SEEK_END)
        tag = reader.read(16)
        reader.seek(len(MAGIC) + 28)
        remaining = size - len(MAGIC) - 28 - 16
        decryptor = Cipher(algorithms.AES(derive_key(passphrase(), salt)), modes.GCM(nonce, tag)).decryptor()
        digest = hashlib.sha256()
        with destination.open("xb") as writer:
            while remaining:
                chunk = reader.read(min(CHUNK, remaining))
                if not chunk:
                    raise RuntimeError("backup is truncated")
                remaining -= len(chunk)
                plaintext = decryptor.update(chunk)
                digest.update(plaintext)
                writer.write(plaintext)
            writer.write(decryptor.finalize())
    return digest.hexdigest()


def safe_database_url(url: str) -> str:
    parsed = urlsplit(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    host = parsed.hostname or "localhost"
    netloc = host
    if parsed.port:
        netloc += f":{parsed.port}"
    if parsed.username:
        netloc = f"{parsed.username}@{netloc}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, ""))


def run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(command, text=True, capture_output=True, env=env, check=False)  # noqa: S603
    if result.returncode:
        message = (result.stderr or result.stdout).strip().splitlines()[-1:]
        raise RuntimeError(f"command failed ({command[0]}): {message[0] if message else 'unknown error'}")


def docker_dump(container: str, db: str, user: str, destination: Path) -> None:
    remote = f"/tmp/seedance-backup-{secrets.token_hex(8)}.dump"
    try:
        run(["docker", "exec", container, "pg_dump", "-U", user, "-d", db, "-Fc", "-f", remote])
        run(["docker", "cp", f"{container}:{remote}", str(destination)])
    finally:
        subprocess.run(["docker", "exec", container, "rm", "-f", remote], capture_output=True, check=False)  # noqa: S603


def direct_dump(url: str, destination: Path) -> None:
    if not shutil.which("pg_dump"):
        raise RuntimeError("pg_dump is not installed; use --docker-container")
    parsed = urlsplit(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.password:
        env["PGPASSWORD"] = parsed.password
    run(["pg_dump", "-Fc", "-f", str(destination), safe_database_url(url)], env=env)


def docker_restore(container: str, db: str, user: str, source: Path) -> None:
    remote = f"/tmp/seedance-restore-{secrets.token_hex(8)}.dump"
    try:
        run(["docker", "cp", str(source), f"{container}:{remote}"])
        run([
            "docker", "exec", container, "pg_restore", "-U", user, "-d", db,
            "--clean", "--if-exists", "--no-owner", remote,
        ])
    finally:
        subprocess.run(["docker", "exec", container, "rm", "-f", remote], capture_output=True, check=False)  # noqa: S603


def direct_restore(url: str, source: Path) -> None:
    if not shutil.which("pg_restore"):
        raise RuntimeError("pg_restore is not installed; use --docker-container")
    parsed = urlsplit(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.password:
        env["PGPASSWORD"] = parsed.password
    run(["pg_restore", "--clean", "--if-exists", "--no-owner", "-d", safe_database_url(url), str(source)], env=env)


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup = subparsers.add_parser("backup")
    backup.add_argument("--output-dir", type=Path, default=Path("backups/postgres"))
    backup.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    backup.add_argument("--docker-container")
    backup.add_argument("--database", default="seedance")
    backup.add_argument("--user", default="seedance")

    restore = subparsers.add_parser("restore")
    restore.add_argument("backup", type=Path)
    restore.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    restore.add_argument("--docker-container")
    restore.add_argument("--database", default="seedance")
    restore.add_argument("--user", default="seedance")
    restore.add_argument("--verify-only", action="store_true")
    restore.add_argument("--confirm-restore", action="store_true")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="seedance-pg-") as temp:
        dump = Path(temp) / "database.dump"
        if args.command == "backup":
            if args.docker_container:
                docker_dump(args.docker_container, args.database, args.user, dump)
            elif args.database_url:
                direct_dump(args.database_url, dump)
            else:
                raise RuntimeError("DATABASE_URL or --docker-container is required")
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            destination = args.output_dir / f"seedance-{timestamp}.dump.enc"
            checksum = encrypt_file(dump, destination)
            print(f"backup={destination} plaintext_sha256={checksum} bytes={destination.stat().st_size}")
            return 0

        checksum = decrypt_file(args.backup, dump)
        if args.verify_only:
            print(f"verified={args.backup} plaintext_sha256={checksum}")
            return 0
        if not args.confirm_restore:
            raise RuntimeError("restore is destructive; pass --confirm-restore")
        if args.docker_container:
            docker_restore(args.docker_container, args.database, args.user, dump)
        elif args.database_url:
            direct_restore(args.database_url, dump)
        else:
            raise RuntimeError("DATABASE_URL or --docker-container is required")
        print(f"restored={args.backup} plaintext_sha256={checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
