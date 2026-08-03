"""Global test safety rails.

The test suite is offline by default. Tests that exercise an HTTP client must use
``httpx.MockTransport`` or the in-process ASGI transport explicitly.
"""

from __future__ import annotations

import os
import ipaddress
import socket

import pytest


# Set deterministic, non-secret values before application modules are imported
# during test collection. ``main.load_dotenv`` will not override these values.
_TEST_ENV = {
    "APP_ENV": "test",
    "SEEDANCE20_URL": "https://provider.invalid",
    "SEEDANCE20_KEY": "[ENCRYPTION_KEY]",
    "VM_SEEDANCE_20": "doubao-seedance-2-0-fast-260128",
    "VM_SEEDANCE_20_STANDARD": "doubao-seedance-2-0-260128",
    "SQLITE_DB_PATH": "data/test.db",
    "OUTPUT_DIR": "outputs-test",
    "OSS_KEY_ID": "",
    "OSS_ACCESSKEY": "",
    "OSS_BUCKET_NAME": "",
    "IMGBB_API_KEY": "",
    "TEMPFILE_ENABLED": "false",
}
os.environ.update(_TEST_ENV)


@pytest.fixture(autouse=True)
def forbid_real_network(monkeypatch: pytest.MonkeyPatch):
    """Fail immediately if a default test tries to open a real TCP socket."""

    real_connect = socket.socket.connect

    def blocked_connect(sock: socket.socket, address: object) -> None:
        # Windows' ProactorEventLoop creates a loopback socketpair internally.
        # Local mock servers are also allowed; only external network is banned.
        host = address[0] if isinstance(address, tuple) and address else None
        if host in {"localhost", "::1"}:
            return real_connect(sock, address)
        try:
            if host is not None and ipaddress.ip_address(host).is_loopback:
                return real_connect(sock, address)
        except ValueError:
            pass
        raise AssertionError(
            f"Real network access is disabled in tests; use a fake transport: {address!r}"
        )

    monkeypatch.setattr(socket.socket, "connect", blocked_connect)
