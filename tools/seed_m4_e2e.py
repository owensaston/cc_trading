"""Seed an empty, explicitly named M4 E2E database from the fixed M3 snapshot."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from sqlalchemy import func, select

from quant.control.repository import SqlControlRepository
from quant.control.security import hash_password
from quant.data.fixture_registry import register_m3_fixture
from quant.data.metadata import SqlAlchemyMetadataRepository, dataset_versions_table


def seed(database_url: str, data_root: Path, username: str) -> None:
    if "/quant_m4_e2e_" not in database_url:
        raise ValueError("E2E seeding is restricted to a quant_m4_e2e_* database.")
    password = os.environ.get("QUANT_E2E_PASSWORD")
    if not password:
        raise ValueError("QUANT_E2E_PASSWORD must be set in the current process.")
    repository = SqlAlchemyMetadataRepository(database_url)
    with repository.engine.connect() as connection:
        count = connection.execute(
            select(func.count()).select_from(dataset_versions_table)
        ).scalar_one()
    if count:
        raise ValueError("The E2E database is not empty.")

    register_m3_fixture(database_url, data_root)
    SqlControlRepository(database_url).bootstrap_admin(username, hash_password(password))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--username", default="e2e-admin")
    args = parser.parse_args()
    seed(args.database_url, args.data_root.resolve(), args.username)


if __name__ == "__main__":
    main()
