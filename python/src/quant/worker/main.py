"""M4 durable worker process entry point."""

from __future__ import annotations

from quant.config import get_settings
from quant.control.repository import SqlControlRepository
from quant.logging import configure_logging, get_logger
from quant.version import __version__
from quant.worker.service import WorkerService


def run() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)
    logger = get_logger(__name__)
    logger.info("worker_started", version=__version__, **settings.safe_summary())
    WorkerService(settings, SqlControlRepository(settings.database_url)).run_forever()


if __name__ == "__main__":
    run()
