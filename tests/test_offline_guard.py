import socket

import pytest


def test_external_tcp_is_blocked_by_default():
    sock = socket.socket()
    try:
        with pytest.raises(AssertionError, match="Real network access is disabled"):
            sock.connect(("203.0.113.1", 443))
    finally:
        sock.close()
