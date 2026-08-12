"""Validated runtime configuration for API and worker processes."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings shared by all Python entry points."""

    model_config = SettingsConfigDict(
        env_prefix="QUANT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["console", "json"] = "console"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    local_data_root: Path = Path(".local/data")
    artifact_root: Path = Path(".local/artifacts")
    nas_archive_root: Path | None = None
    database_url: str = "postgresql://quant_app:change-me@127.0.0.1:15432/quant"
    redis_url: str = "redis://127.0.0.1:6379/0"
    tushare_token: SecretStr | None = None
    provider_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    provider_max_retries: int = Field(default=3, ge=0, le=10)
    provider_rate_limit_seconds: float = Field(default=0.25, ge=0, le=60)
    factor_rate_limit_seconds: float = Field(default=1.0, ge=0, le=60)
    parquet_target_rows: int = Field(default=250_000, ge=1_000)
    coverage_warning_drop_ratio: float = Field(default=0.05, ge=0, le=1)
    coverage_error_drop_ratio: float = Field(default=0.20, ge=0, le=1)
    staging_retention_days: int = Field(default=7, ge=1, le=365)
    session_ttl_hours: int = Field(default=12, ge=1, le=168)
    worker_poll_seconds: float = Field(default=2.0, gt=0, le=60)
    worker_lease_seconds: int = Field(default=30, ge=10, le=600)
    worker_heartbeat_seconds: int = Field(default=10, ge=1, le=300)
    worker_max_attempts: int = Field(default=3, ge=1, le=10)
    task_timeout_seconds: int = Field(default=900, ge=10, le=86_400)
    task_memory_limit_mb: int = Field(default=4096, ge=256, le=65_536)
    paper_schedule_enabled: bool = False
    paper_schedule_time: str = Field(default="16:30", pattern=r"^\d{2}:\d{2}$")
    paper_timezone: str = "Asia/Shanghai"
    sse_heartbeat_seconds: int = Field(default=15, ge=5, le=120)
    login_rate_limit: int = Field(default=5, ge=1, le=1000)
    web_origin: str = "http://127.0.0.1:5173"

    def safe_summary(self) -> dict[str, str | int]:
        """Return diagnostics without connection strings or credentials."""

        return {
            "environment": self.environment,
            "log_level": self.log_level,
            "log_format": self.log_format,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "local_data_root": str(self.local_data_root),
            "artifact_root": str(self.artifact_root),
            "paper_schedule_enabled": self.paper_schedule_enabled,
            "paper_schedule_time": self.paper_schedule_time,
            "paper_timezone": self.paper_timezone,
            "nas_archive_root": (
                str(self.nas_archive_root) if self.nas_archive_root is not None else "disabled"
            ),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache validated process settings."""

    return Settings()
