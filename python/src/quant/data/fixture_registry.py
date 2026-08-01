"""Register the hash-locked M3 engineering fixture in PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from sqlalchemy import insert, select
from uuid6 import uuid7

from quant.data.metadata import (
    SqlAlchemyMetadataRepository,
    instrument_identifiers_table,
    instruments_table,
)
from quant.data.models import DatasetManifest, DataSnapshotManifest
from quant.data.storage import sha256_file


def _expected_hash(path: Path) -> str:
    sidecar = path.with_name("manifest.sha256")
    if not sidecar.is_file():
        raise ValueError(f"Manifest hash sidecar is missing: {sidecar}")
    return sidecar.read_text(encoding="ascii").split()[0]


def register_m3_fixture(database_url: str, data_root: Path) -> dict[str, Any]:
    root = data_root.resolve()
    manifest_paths = sorted(root.glob("manifests/dataset=*/version=*/manifest.json"))
    if not manifest_paths:
        raise ValueError("No M3 fixture manifests were found.")
    manifests: list[DatasetManifest] = []
    for path in manifest_paths:
        if sha256_file(path) != _expected_hash(path):
            raise ValueError(f"Fixture manifest hash mismatch: {path}")
        manifest = DatasetManifest.model_validate_json(path.read_text(encoding="utf-8"))
        for item in manifest.files:
            target = (root / item.relative_path).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise ValueError(f"Fixture file is missing or unsafe: {item.relative_path}")
            if sha256_file(target) != item.sha256:
                raise ValueError(f"Fixture file hash mismatch: {item.relative_path}")
        manifests.append(manifest)

    snapshot_path = next(root.glob("snapshots/snapshot=*/manifest.json"), None)
    if snapshot_path is None or sha256_file(snapshot_path) != _expected_hash(snapshot_path):
        raise ValueError("Fixture snapshot manifest is missing or has an invalid hash.")
    snapshot = DataSnapshotManifest.model_validate_json(snapshot_path.read_text(encoding="utf-8"))
    repository = SqlAlchemyMetadataRepository(database_url)
    for manifest in manifests:
        existing_version = repository.get(manifest.data_version)
        if existing_version is None:
            repository.save(manifest)
        elif existing_version != manifest:
            raise ValueError(f"Registered version conflicts with fixture: {manifest.data_version}")

    instruments_manifest = next(item for item in manifests if item.dataset.value == "instruments")
    instrument_rows: list[dict[str, Any]] = []
    for item in instruments_manifest.files:
        instrument_rows.extend(pq.ParquetFile(root / item.relative_path).read().to_pylist())
    now = datetime.now(UTC)
    with repository.engine.begin() as connection:
        for row in instrument_rows:
            existing_instrument = (
                connection.execute(
                    select(instruments_table).where(
                        instruments_table.c.instrument_id == row["instrument_id"]
                    )
                )
                .mappings()
                .one_or_none()
            )
            if existing_instrument is None:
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
    existing_snapshot = repository.get_snapshot(snapshot.data_snapshot_id)
    if existing_snapshot is None:
        repository.save_snapshot(snapshot)
    elif existing_snapshot != snapshot:
        raise ValueError(f"Registered snapshot conflicts with fixture: {snapshot.data_snapshot_id}")
    return {
        "fixture": "m3-engineering-fixture",
        "data_snapshot_id": snapshot.data_snapshot_id,
        "versions": len(manifests),
        "instruments": len(instrument_rows),
        "start_date": snapshot.start_date.isoformat(),
        "end_date": snapshot.end_date.isoformat(),
    }
