"""Minimal worker process entry point for milestone 1."""

from __future__ import annotations

from quant.config import get_settings
from quant.logging import configure_logging, get_logger
from quant.version import __version__


def run() -> None:
    """Validate configuration and prove the isolated worker entry point."""

    settings = get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)
    logger = get_logger(__name__)
    logger.info("worker_configuration_valid", version=__version__, **settings.safe_summary())


if __name__ == "__main__":  # pragma: no cover - console entry point
    run()
