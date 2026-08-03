"""Environment-aware application settings.

The uppercase attribute names are retained during the migration window so the
legacy SQLite routes can keep running while production services move to the new
application factory and SQLAlchemy stack.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    APP_ENV: Environment = "development"
    APP_NAME: str = "Seedance 2.0"
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8001
    LOG_LEVEL: str = "INFO"
    LOG_TO_FILE: bool = False

    DATABASE_URL: str = "sqlite+aiosqlite:///data/app.db"
    REDIS_URL: str = "redis://127.0.0.1:6379/0"
    SQLITE_DB_PATH: str = "data/app.db"
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=200)
    DB_POOL_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=120)
    DB_POOL_RECYCLE_SECONDS: int = Field(default=3600, ge=60, le=86_400)
    JWT_SECRET_KEY: str = Field(
        default="development-only-jwt-secret-change-me-000000",
        repr=False,
    )
    ENCRYPTION_KEY: str = Field(
        default="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        repr=False,
    )
    ENCRYPTION_KEY_VERSION: str = "v1"
    ENCRYPTION_PREVIOUS_KEYS: str = Field(default="{}", repr=False)
    ACCESS_TOKEN_TTL_SECONDS: int = 900
    REFRESH_TOKEN_TTL_SECONDS: int = 604800
    MAX_REQUEST_BODY_MB: int = Field(default=210, ge=1, le=512)
    REQUEST_TIMEOUT_SECONDS: float = Field(default=120, ge=1, le=600)
    MAX_CONCURRENT_REQUESTS: int = Field(default=100, ge=1, le=5000)
    SECURITY_HSTS_SECONDS: int = Field(default=31_536_000, ge=0, le=63_072_000)
    METRICS_ENABLED: bool = True
    METRICS_BEARER_TOKEN: str = Field(default="", repr=False)
    ERROR_ALERT_WEBHOOK_URL: str = Field(default="", repr=False)

    RATE_LIMIT_REGISTER_PER_HOUR: int = Field(default=5, ge=1, le=1000)
    RATE_LIMIT_LOGIN_PER_MINUTE: int = Field(default=10, ge=1, le=1000)
    RATE_LIMIT_CREATE_TASK_PER_MINUTE: int = Field(default=10, ge=1, le=1000)
    RATE_LIMIT_UPLOAD_PER_MINUTE: int = Field(default=20, ge=1, le=1000)
    RATE_LIMIT_CREDENTIAL_TEST_PER_MINUTE: int = Field(default=10, ge=1, le=1000)

    DOMAIN: str = "localhost"
    ALLOWED_ORIGINS: str = "http://127.0.0.1:8001,http://localhost:8001"
    REGISTRATION_ENABLED: bool = True
    WRITE_FREEZE_ENABLED: bool = False
    START_EMBEDDED_WORKER: bool = True
    WORKER_BATCH_SIZE: int = Field(default=10, ge=1, le=100)
    WORKER_POLL_INTERVAL_SECONDS: float = Field(default=2.0, ge=0.1, le=60)
    WORKER_LEASE_SECONDS: int = Field(default=90, ge=10, le=3600)
    WORKER_FINALIZATION_LEASE_SECONDS: int = Field(default=900, ge=60, le=7200)
    WORKER_MAX_ATTEMPTS: int = Field(default=8, ge=1, le=32)
    WORKER_METRICS_PORT: int = Field(default=9100, ge=1024, le=65535)

    # Legacy provider fields remain development-only until P4/P5 removes the
    # global credential path from all browser-facing APIs.
    SEEDANCE20_URL: str = "https://gateway.microflow.ai"
    SEEDANCE20_KEY: str = Field(default="[ENCRYPTION_KEY]", repr=False)
    SEEDANCE20_MODEL_ID: str = Field(
        default="doubao-seedance-2-0-fast-260128", alias="VM_SEEDANCE_20"
    )
    SEEDANCE20_STANDARD_MODEL_ID: str = Field(
        default="doubao-seedance-2-0-260128", alias="VM_SEEDANCE_20_STANDARD"
    )

    OSS_KEY_ID: str = Field(default="", repr=False)
    OSS_ACCESSKEY: str = Field(default="", repr=False)
    OSS_BUCKET_NAME: str = ""
    OSS_ENDPOINT: str = "oss-cn-shanghai.aliyuncs.com"
    OSS_URI: str = "your_bucket_name.oss-cn-shanghai.aliyuncs.com"
    IMGBB_API_KEY: str = Field(default="", repr=False)
    IMGBB_EXPIRATION: int = 3600
    TEMPFILE_ENABLED: bool = False
    TEMPFILE_EXPIRY_HOURS: int = 6

    STORAGE_BUCKET: str = "private"
    THUMBNAIL_BUCKET: str = "thumbnails"
    OUTPUT_DIR: str = "outputs"
    MAX_IMAGE_UPLOAD_MB: int = Field(default=20, ge=1, le=20)
    MAX_AUDIO_UPLOAD_MB: int = Field(default=50, ge=1, le=50)
    MAX_VIDEO_UPLOAD_MB: int = Field(default=200, ge=1, le=200)
    MAX_IMAGE_PIXELS: int = Field(default=40_000_000, ge=1_000_000, le=100_000_000)
    MAX_VIDEO_DURATION_SECONDS: int = Field(default=600, ge=1, le=3600)
    MAX_VIDEO_WIDTH: int = Field(default=3840, ge=320, le=7680)
    MAX_VIDEO_HEIGHT: int = Field(default=2160, ge=240, le=4320)
    LIMIT_SEEDANCE_20: int = 10

    MODELS: dict[str, dict] = Field(default_factory=dict)
    MODEL_CONCURRENCY_LIMITS: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_environment(self) -> "Settings":
        if self.APP_ENV == "production":
            errors: list[str] = []
            if not self.DATABASE_URL.startswith("postgresql+asyncpg://"):
                errors.append("DATABASE_URL must use postgresql+asyncpg in production")
            if len(self.JWT_SECRET_KEY) < 32 or self.JWT_SECRET_KEY.startswith("development-"):
                errors.append("JWT_SECRET_KEY must be a strong production secret")
            try:
                decoded = base64.urlsafe_b64decode(self.ENCRYPTION_KEY.encode("ascii"))
                if len(decoded) != 32 or decoded == b"0" * 32:
                    raise ValueError
            except (ValueError, UnicodeEncodeError):
                errors.append("ENCRYPTION_KEY must be a non-default Fernet key")
            origins = self.allowed_origins
            if not origins or any(origin == "*" or not origin.startswith("https://") for origin in origins):
                errors.append("ALLOWED_ORIGINS must contain explicit HTTPS origins")
            if self.START_EMBEDDED_WORKER:
                errors.append("START_EMBEDDED_WORKER must be false in production")
            if self.METRICS_ENABLED and len(self.METRICS_BEARER_TOKEN) < 24:
                errors.append("METRICS_BEARER_TOKEN must protect production metrics")
            if self.ERROR_ALERT_WEBHOOK_URL and not self.ERROR_ALERT_WEBHOOK_URL.startswith("https://"):
                errors.append("ERROR_ALERT_WEBHOOK_URL must use HTTPS")
            if errors:
                raise ValueError("; ".join(errors))

        configured = bool(
            self.SEEDANCE20_URL
            and self.SEEDANCE20_KEY
            and self.SEEDANCE20_KEY != "[ENCRYPTION_KEY]"
        )
        self.MODELS = {
            "seedance-2.0": {
                "id": self.SEEDANCE20_STANDARD_MODEL_ID,
                "name": "Seedance 2.0 Standard",
                "available": configured,
                "supports": [
                    "text",
                    "first_frame",
                    "last_frame",
                    "reference_image",
                    "reference_video",
                    "reference_audio",
                ],
                "ratios": ["16:9", "9:16", "1:1", "21:9", "4:3", "3:4"],
                "durations": list(range(4, 16)),
                "has_audio": True,
                "resolutions": ["480p", "720p", "1080p"],
            },
            "seedance-2.0-fast": {
                "id": self.SEEDANCE20_MODEL_ID,
                "name": "Seedance 2.0 Fast",
                "available": configured,
                "supports": [
                    "text",
                    "first_frame",
                    "last_frame",
                    "reference_image",
                    "reference_video",
                    "reference_audio",
                ],
                "ratios": ["16:9", "9:16", "1:1", "21:9", "4:3", "3:4"],
                "durations": list(range(4, 16)),
                "has_audio": True,
                "resolutions": ["480p", "720p"],
            },
        }
        self.MODEL_CONCURRENCY_LIMITS = {
            "seedance-2.0": self.LIMIT_SEEDANCE_20,
            "seedance-2.0-fast": self.LIMIT_SEEDANCE_20,
        }
        return self

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]

    @property
    def cookie_secure(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def use_legacy_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite+")

    @property
    def OSS_ENABLED(self) -> bool:
        return bool(self.OSS_KEY_ID and self.OSS_ACCESSKEY and self.OSS_BUCKET_NAME)

    @property
    def IMGBB_ENABLED(self) -> bool:
        return bool(self.IMGBB_API_KEY)

    def ensure_runtime_directories(self) -> None:
        for subdirectory in ("videos", "thumbnails", "tmp"):
            (Path(self.OUTPUT_DIR) / subdirectory).mkdir(parents=True, exist_ok=True)


def load_settings(**overrides: Any) -> Settings:
    """Create an isolated settings instance for factories and tests."""

    return Settings(**overrides)


try:
    settings = load_settings()
except ValidationError:
    # Preserve Pydantic's structured startup error without replacing it with a
    # weak fallback configuration.
    raise
