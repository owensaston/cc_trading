"""Initialize the single local M4 administrator without default credentials."""

from __future__ import annotations

import getpass

import typer

from quant.config import get_settings
from quant.control.repository import SqlControlRepository
from quant.control.security import hash_password

app = typer.Typer(no_args_is_help=True)


@app.callback()
def auth_commands() -> None:
    """Manage local authentication state."""


@app.command("bootstrap-admin")
def bootstrap_admin(
    username: str = typer.Option("admin", help="Local administrator name."),
) -> None:
    password = getpass.getpass("Administrator password: ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise typer.BadParameter("Passwords do not match.")
    user_id = SqlControlRepository(get_settings().database_url).bootstrap_admin(
        username, hash_password(password)
    )
    typer.echo(f"Administrator initialized: {user_id}")


def run() -> None:
    app()


if __name__ == "__main__":
    run()
