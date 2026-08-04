"""Small unauthenticated DAST smoke against a running Seedance web instance."""

from __future__ import annotations

import argparse
import socket
import ssl
from urllib.parse import urlsplit

import httpx


REQUIRED_HEADERS = {
    "content-security-policy",
    "referrer-policy",
    "x-content-type-options",
    "x-frame-options",
    "x-request-id",
}


def oversized_status(base_url: str, ca_file: str | None = None) -> int:
    parsed = urlsplit(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection = socket.create_connection((host, port), timeout=10)
    if parsed.scheme == "https":
        connection = ssl.create_default_context(cafile=ca_file).wrap_socket(
            connection, server_hostname=host
        )
    prefix = parsed.path.rstrip("/")
    request = (
        f"POST {prefix}/api/auth/login HTTP/1.1\r\nHost: {host}\r\n"
        "Content-Type: application/json\r\nContent-Length: 1073741824\r\nConnection: close\r\n\r\n"
    )
    try:
        connection.sendall(request.encode("ascii"))
        status_line = connection.recv(1024).split(b"\r\n", 1)[0]
    finally:
        connection.close()
    return int(status_line.split()[1])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument(
        "--ca-file",
        help="PEM CA/certificate used to verify an HTTPS staging endpoint",
    )
    args = parser.parse_args()
    failures: list[str] = []
    verify: bool | ssl.SSLContext = (
        ssl.create_default_context(cafile=args.ca_file) if args.ca_file else True
    )
    with httpx.Client(
        base_url=args.base_url,
        timeout=10,
        follow_redirects=False,
        verify=verify,
    ) as client:
        login = client.get("/login")
        if login.status_code != 200:
            failures.append(f"GET /login returned {login.status_code}")
        missing = REQUIRED_HEADERS.difference({item.casefold() for item in login.headers})
        if missing:
            failures.append(f"security headers missing: {', '.join(sorted(missing))}")
        if login.headers.get("cache-control") != "no-store":
            failures.append("login response is cacheable")

        for path in ("/api/auth/me", "/api/admin/users", "/api/tasks", "/api/media"):
            response = client.get(path)
            if response.status_code not in {401, 404, 405}:
                failures.append(f"unauthenticated {path} returned {response.status_code}")

        traversal = client.get("/static/../.env")
        if traversal.status_code not in {400, 404}:
            failures.append(f"path traversal probe returned {traversal.status_code}")

    oversized = oversized_status(args.base_url, args.ca_file)
    if oversized != 413:
        failures.append(f"oversized request returned {oversized}")

    if failures:
        print("[FAIL] basic DAST")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("[PASS] basic DAST")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
