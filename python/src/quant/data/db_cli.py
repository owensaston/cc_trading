"""Database migration command line."""

from __future__ import annotations

from pathlib import Path

import typer
from alembic import command
from alembic.config import Config

from quant.config import get_settings
from quant.data.metadata import normalize_database_url

app = typer.Typer(help="Manage quant-system database migrations.", no_args_is_help=True)


def _config() -> Config:
    root = Path(__file__).resolve().parents[4]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "database" / "migrations"))
    config.set_main_option("sqlalchemy.url", normalize_database_url(get_settings().database_url))
    return config


@app.command()
def upgrade(revision: str = typer.Argument("head")) -> None:
    """Upgrade the configured database to a revision."""

    command.upgrade(_config(), revision)


@app.command()
def current() -> None:
    """Show the configured database revision."""

    command.current(_config(), verbose=True)


def run() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    run()
