"""Seed an empty, explicitly named M4 E2E database from the fixed M3 snapshot."""

from __future__ import annotations

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq
from sqlalchemy import func, insert, select
from uuid6 import uuid7

from quant.control.repository import SqlControlRepository
from quant.control.security import hash_password
from quant.data.metadata import (
    SqlAlchemyMetadataRepository,
    dataset_versions_table,
    instrument_identifiers_table,
    instruments_table,
)
from quant.data.models import DatasetManifest, DataSnapshotManifest
from quant.data.storage import sha256_file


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

    manifests: list[DatasetManifest] = []
    for path in sorted(data_root.glob("manifests/dataset=*/version=*/manifest.json")):
        manifest = DatasetManifest.model_validate_json(path.read_text(encoding="utf-8"))
        if (
            sha256_file(path)
            != path.with_name("manifest.sha256").read_text(encoding="ascii").split()[0]
        ):
            raise ValueError(f"Fixture manifest hash mismatch: {path}")
        repository.save(manifest)
        manifests.append(manifest)

    instruments_manifest = next(item for item in manifests if item.dataset.value == "instruments")
    instrument_rows: list[dict[str, object]] = []
    for item in instruments_manifest.files:
        instrument_rows.extend(pq.ParquetFile(data_root / item.relative_path).read().to_pylist())
    now = datetime.now(UTC)
    with repository.engine.begin() as connection:
        for row in instrument_rows:
            connection.execute(
                insert(instruments_table).values(
                    instrument_id=row["instrument_id"],
                    asset_type=row["asset_type"],
                    name=row["name"],
                    listed_date=row["listed_date"],
                    delisted_date=row["delisted_date"],
                    is_st=row["is_st"],
                    created_at_utc=now,
                )
            )
            connection.execute(
                insert(instrument_identifiers_table).values(
                    identifier_id=str(uuid7()),
                    instrument_id=row["instrument_id"],
                    exchange=row["exchange"],
                    local_code=row["local_code"],
                    valid_from=row["listed_date"],
                    valid_to=row["delisted_date"],
                )
            )
    snapshot_path = next(data_root.glob("snapshots/snapshot=*/manifest.json"))
    snapshot = DataSnapshotManifest.model_validate_json(snapshot_path.read_text(encoding="utf-8"))
    repository.save_snapshot(snapshot)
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
