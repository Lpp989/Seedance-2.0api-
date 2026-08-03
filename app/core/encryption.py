from __future__ import annotations

import json
from collections.abc import Mapping

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings


class SecretDecryptionError(ValueError):
    pass


class CredentialCipher:
    """Version-aware Fernet encryption without plaintext or key logging."""

    def __init__(self, current_version: str, keys: Mapping[str, str]):
        if current_version not in keys:
            raise ValueError("current encryption key version is missing")
        self.current_version = current_version
        self._ciphers = {version: Fernet(key.encode("ascii")) for version, key in keys.items()}

    @classmethod
    def from_settings(cls, settings: Settings) -> "CredentialCipher":
        try:
            previous = json.loads(settings.ENCRYPTION_PREVIOUS_KEYS or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("ENCRYPTION_PREVIOUS_KEYS must be a JSON object") from exc
        if not isinstance(previous, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in previous.items()
        ):
            raise ValueError("ENCRYPTION_PREVIOUS_KEYS must map versions to Fernet keys")
        keys = {**previous, settings.ENCRYPTION_KEY_VERSION: settings.ENCRYPTION_KEY}
        return cls(settings.ENCRYPTION_KEY_VERSION, keys)

    def encrypt(self, plaintext: str) -> tuple[str, str]:
        if not plaintext:
            raise ValueError("API key cannot be empty")
        token = self._ciphers[self.current_version].encrypt(plaintext.encode("utf-8")).decode("ascii")
        return token, self.current_version

    def decrypt(self, ciphertext: str, version: str) -> str:
        cipher = self._ciphers.get(version)
        if cipher is None:
            raise SecretDecryptionError("credential encryption key version is unavailable")
        try:
            return cipher.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError, ValueError) as exc:
            raise SecretDecryptionError("credential cannot be decrypted") from exc

    def reencrypt(self, ciphertext: str, version: str) -> tuple[str, str]:
        return self.encrypt(self.decrypt(ciphertext, version))
