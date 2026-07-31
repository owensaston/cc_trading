"""Validated runtime configuration for API and worker processes."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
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
    database_url: str = "postgresql://quant_app:change-me@127.0.0.1:15432/quant"
    redis_url: str = "redis://127.0.0.1:6379/0"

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
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache validated process settings."""

    return Settings()
