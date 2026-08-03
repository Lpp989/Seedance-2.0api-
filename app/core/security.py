from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.api.errors import APIError
from app.config import Settings


PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
_DUMMY_HASH = PASSWORD_HASHER.hash("not-a-real-user-password-123")


def normalize_username(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def normalize_email(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def validate_password(password: str, username: str) -> None:
    if len(password) < 8 or len(password) > 256:
        raise APIError(422, "password_policy_failed", "密码长度必须为 8 到 256 位。")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise APIError(422, "password_policy_failed", "密码必须同时包含字母和数字。")
    if normalize_username(password) == normalize_username(username):
        raise APIError(422, "password_policy_failed", "密码不能与用户名相同。")


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    candidate = password_hash or _DUMMY_HASH
    try:
        valid = PASSWORD_HASHER.verify(candidate, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        valid = False
    return bool(valid and password_hash)


def issue_access_token(settings: Settings, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "type": "access",
        "iat": now,
        "exp": now + timedelta(seconds=settings.ACCESS_TOKEN_TTL_SECONDS),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm="HS256")


def decode_access_token(settings: Settings, token: str) -> tuple[uuid.UUID, uuid.UUID]:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=["HS256"])
        if payload.get("type") != "access":
            raise ValueError("wrong token type")
        return uuid.UUID(payload["sub"]), uuid.UUID(payload["sid"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise APIError(401, "authentication_required", "登录已过期，请重新登录。") from exc


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(settings: Settings, token: str) -> str:
    return hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"), token.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def hash_user_agent(value: str | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()


def minimize_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    prefix = 24 if address.version == 4 else 64
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))
