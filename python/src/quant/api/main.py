"""Minimal milestone-1 API application."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI

from quant.config import Settings, get_settings
from quant.logging import configure_logging, get_logger
from quant.version import __version__


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create an application without hidden global setup, enabling tests."""

    runtime_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        configure_logging(
            level=runtime_settings.log_level,
            log_format=runtime_settings.log_format,
        )
        logger = get_logger(__name__)
        logger.info("api_started", version=__version__, **runtime_settings.safe_summary())
        yield
        logger.info("api_stopped")

    app = FastAPI(
        title="Quant System API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.get("/api/v1/system/health/live", tags=["system"])
    async def liveness() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/v1/system/health/ready", tags=["system"])
    async def readiness() -> dict[str, Any]:
        # Dependency probes are added with the PostgreSQL/Redis repositories.
        return {
            "status": "ready",
            "version": __version__,
            "environment": runtime_settings.environment,
        }

    return app


app = create_app()


def run() -> None:
    """Run the development API entry point."""

    settings = get_settings()
    uvicorn.run(
        "quant.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "development",
    )


if __name__ == "__main__":  # pragma: no cover - console entry point
    run()
