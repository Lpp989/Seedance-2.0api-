from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit


SENSITIVE = ("authorization", "api_key", "apikey", "secret", "token", "password", "cookie", "signature")


def redact(value: Any, key: str = "") -> Any:
    if any(marker in key.casefold() for marker in SENSITIVE):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str) and value.startswith(("http://", "https://")):
        parsed = urlsplit(value)
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    return value
