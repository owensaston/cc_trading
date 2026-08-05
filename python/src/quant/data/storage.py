"""Parquet data-lake writer, immutable manifest publisher and NAS archiver."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq
from uuid6 import uuid7

from quant.data.metadata import MetadataRepository
from quant.data.models import (
    AdjustmentFactorRecord,
    CorporateActionRecord,
    DailyBarSourceRecord,
    DataBatch,
    DatasetManifest,
    DatasetName,
    InstrumentRecord,
    PriceLimitRecord,
    PublishedFile,
    QualityReport,
    TradeCalendarRecord,
    TradingStatusRecord,
)
from quant.data.schemas import SCHEMA_VERSIONS

RECORD_MODELS = {
    DatasetName.INSTRUMENTS: InstrumentRecord,
    DatasetName.TRADE_CALENDAR: TradeCalendarRecord,
    DatasetName.DAILY_BARS: DailyBarSourceRecord,
    DatasetName.ADJUSTMENT_FACTORS: AdjustmentFactorRecord,
    DatasetName.TRADING_STATUS: TradingStatusRecord,
    DatasetName.PRICE_LIMITS: PriceLimitRecord,
    DatasetName.CORPORATE_ACTIONS: CorporateActionRecord,
}

# Datasets that exist only as rule/derivation outputs and therefore live in
# the gold layer even though their Arrow contracts are the silver ones.
GOLD_DERIVED_DATASETS = frozenset({
    DatasetName.ADJUSTED_DAILY_BARS,
    DatasetName.PRICE_LIMITS,
    DatasetName.TRADING_STATUS,
})


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def atomic_replace(source: Path, target: Path, *, attempts: int = 6) -> None:
    """Atomically replace a path, tolerating short-lived Windows scanner locks."""

    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt + 1 == attempts:
                raise
            time.sleep(0.05 * (2**attempt))


class DataLakePublisher:
    def __init__(
        self,
        local_root: Path,
        repository: MetadataRepository,
        *,
        nas_root: Path | None = None,
        target_rows: int = 250_000,
    ) -> None:
        self.local_root = local_root.resolve()
        self.repository = repository
        self.nas_root = nas_root.resolve() if nas_root is not None else None
        self.target_rows = target_rows

    def write_bronze(self, batch: DataBatch[Any]) -> Path:
        """Write a content-addressed provider batch without exposing it as published data."""

        source_rows: tuple[dict[str, Any], ...]
        if batch.raw_records:
            source_rows = batch.raw_records
        else:
            source_rows = tuple(record.model_dump(mode="json") for record in batch.records)
        rows = [
            {
                "source": batch.provider_id,
                "source_endpoint": batch.endpoint,
                "dataset": batch.dataset.value,
                "task_id": batch.task_id,
                "segment_id": batch.segment_id,
                "requested_at_utc": batch.requested_at_utc,
                "received_at_utc": batch.received_at_utc,
                "raw_row_number": row_number,
                "request_parameters_json": json.dumps(
                    batch.request_parameters,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "source_schema_fingerprint": batch.source_schema_fingerprint,
                "raw_payload_json": json.dumps(
                    raw,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ),
            }
            for row_number, raw in enumerate(source_rows)
        ]
        request_hash = hashlib.sha256(
            canonical_json_bytes(
                {
                    "provider": batch.provider_id,
                    "dataset": batch.dataset.value,
                    "parameters": batch.request_parameters,
                    "records": [record.model_dump(mode="json") for record in batch.records],
                }
            )
        ).hexdigest()
        directory = (
            self.local_root
            / "bronze"
            / f"source={batch.provider_id}"
            / f"dataset={batch.dataset.value}"
            / f"ingest_date={batch.received_at_utc.date().isoformat()}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"content={request_hash}.parquet"
        sidecar = target.with_suffix(".batch.json")
        if target.exists() and sidecar.exists():
            return target
        temporary = target.with_suffix(".parquet.tmp")
        table = (
            pa.Table.from_pylist(rows)
            if rows
            else pa.table({"_empty": pa.array([], pa.bool_())})
        )
        if not target.exists():
            pq.write_table(table, temporary, compression="zstd")
            atomic_replace(temporary, target)
        temporary_sidecar = sidecar.with_suffix(".json.tmp")
        temporary_sidecar.write_text(batch.model_dump_json(), encoding="utf-8")
        atomic_replace(temporary_sidecar, sidecar)
        return target

    def load_bronze_batch(self, relative_path: str) -> DataBatch[Any]:
        path = (self.local_root / relative_path).resolve()
        if not path.is_relative_to(self.local_root) or path.suffix != ".parquet":
            raise ValueError("Bronze checkpoint path is unsafe.")
        sidecar = path.with_suffix(".batch.json")
        batch = DataBatch[Any].model_validate_json(sidecar.read_text(encoding="utf-8"))
        record_model = RECORD_MODELS.get(batch.dataset)
        if record_model is not None:
            batch = batch.model_copy(update={
                "records": tuple(
                    record_model.model_validate(item)  # type: ignore[attr-defined]
                    for item in batch.records
                )
            })
        return batch

    def publish(
        self,
        *,
        dataset: DatasetName,
        table: pa.Table,
        quality_report: QualityReport,
        sources: tuple[str, ...],
        source_query_window: dict[str, str],
        producer_git_sha: str,
        producer_code_hash: str,
        request_key: str | None = None,
        series_key: str | None = None,
    ) -> DatasetManifest:
        request_key = request_key or hashlib.sha256(
            canonical_json_bytes(source_query_window)
        ).hexdigest()
        series_key = series_key or request_key
        publication_fingerprint = hashlib.sha256(
            canonical_json_bytes(
                {
                    "dataset": dataset.value,
                    "schema": SCHEMA_VERSIONS[dataset],
                    "content": quality_report.content_fingerprint,
                    "producer_code_hash": producer_code_hash,
                }
            )
        ).hexdigest()
        existing = self.repository.find_by_publication(
            dataset.value, publication_fingerprint
        )
        if existing is not None:
            return existing
        previous = self.repository.latest(dataset.value, series_key)
        version_id = str(uuid7())
        now = datetime.now(UTC)
        status: Literal["published", "quarantined"] = (
            "published" if quality_report.publishable else "quarantined"
        )
        layer = "gold" if dataset in GOLD_DERIVED_DATASETS else "silver"
        if status == "quarantined":
            layer = "quarantine"
        staging = self.local_root / "staging" / f"version={version_id}"
        final_root = self.local_root / layer / f"dataset={dataset.value}" / f"version={version_id}"
        staging.mkdir(parents=True, exist_ok=False)
        try:
            self._write_partitioned(table, staging)
            quality_path = staging / "quality-report.json"
            quality_path.write_bytes(
                canonical_json_bytes(json.loads(quality_report.model_dump_json()))
            )
            final_root.parent.mkdir(parents=True, exist_ok=True)
            atomic_replace(staging, final_root)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

        published_files = tuple(
            PublishedFile(
                relative_path=path.relative_to(self.local_root).as_posix(),
                sha256=sha256_file(path),
                row_count=pq.ParquetFile(path).metadata.num_rows,
                size_bytes=path.stat().st_size,
            )
            for path in sorted(final_root.rglob("*.parquet"))
        )
        archive_status: Literal["not_configured", "pending", "archived", "failed"] = (
            "pending" if self.nas_root is not None else "not_configured"
        )

        rows = table.to_pylist()
        date_field = "trade_date" if "trade_date" in table.column_names else "effective_date"
        dates = [
            row[date_field]
            for row in rows
            if date_field in row and row[date_field] is not None
        ]
        instruments = {
            str(row["instrument_id"]) for row in rows if row.get("instrument_id") is not None
        }
        manifest = DatasetManifest(
            dataset=dataset,
            data_version=version_id,
            status=status,
            source=sources,
            source_query_window=source_query_window,
            canonical_schema_version=SCHEMA_VERSIONS[dataset],
            created_at_utc=now,
            published_at_utc=now if status == "published" else None,
            producer_git_sha=producer_git_sha,
            producer_code_hash=producer_code_hash,
            row_count=table.num_rows,
            instrument_count=len(instruments),
            min_trade_date=min(dates, default=None),
            max_trade_date=max(dates, default=None),
            files=published_files,
            quality_report=quality_report,
            supersedes_version_id=previous.data_version if previous is not None else None,
            archive_status=archive_status,
            request_key=request_key,
            series_key=series_key,
            publication_fingerprint=publication_fingerprint,
        )
        manifest_directory = (
            self.local_root / "manifests" / f"dataset={dataset.value}" / f"version={version_id}"
        )
        manifest_directory.mkdir(parents=True, exist_ok=False)
        manifest_path = manifest_directory / "manifest.json"
        manifest_bytes = canonical_json_bytes(json.loads(manifest.model_dump_json()))
        manifest_path.write_bytes(manifest_bytes)
        manifest_hash_path = manifest_directory / "manifest.sha256"
        manifest_hash_path.write_text(
            hashlib.sha256(manifest_bytes).hexdigest() + "  manifest.json\n",
            encoding="ascii",
        )
        self.repository.save(manifest)
        if self.nas_root is not None:
            self.archive(manifest)
        return manifest

    def verify(self, manifest: DatasetManifest) -> list[str]:
        errors: list[str] = []
        for item in manifest.files:
            path = self.local_root / item.relative_path
            if not path.is_file():
                errors.append(f"missing:{item.relative_path}")
            elif sha256_file(path) != item.sha256:
                errors.append(f"hash:{item.relative_path}")
        manifest_directory = (
            self.local_root
            / "manifests"
            / f"dataset={manifest.dataset.value}"
            / f"version={manifest.data_version}"
        )
        manifest_path = manifest_directory / "manifest.json"
        hash_path = manifest_directory / "manifest.sha256"
        if not manifest_path.is_file() or not hash_path.is_file():
            errors.append("missing:manifest")
        else:
            expected = hash_path.read_text(encoding="ascii").split()[0]
            if sha256_file(manifest_path) != expected:
                errors.append("hash:manifest")
        return errors

    def archive(self, manifest: DatasetManifest) -> bool:
        if self.nas_root is None:
            return False
        paths = [self.local_root / item.relative_path for item in manifest.files]
        manifest_directory = (
            self.local_root
            / "manifests"
            / f"dataset={manifest.dataset.value}"
            / f"version={manifest.data_version}"
        )
        paths.extend((manifest_directory / "manifest.json", manifest_directory / "manifest.sha256"))
        success = all(
            self._copy_verified(path, self.nas_root / path.relative_to(self.local_root))
            for path in paths
        )
        self.repository.record_archive_attempt(
            manifest.data_version,
            str(self.nas_root),
            "archived" if success else "failed",
            {"verified_files": len(paths) if success else 0},
        )
        return success

    def _write_partitioned(self, table: pa.Table, staging: Path) -> list[Path]:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in table.to_pylist():
            parts: list[str] = []
            if row.get("asset_type") is not None:
                parts.append(f"asset_type={row['asset_type']}")
            if row.get("exchange") is not None:
                parts.append(f"exchange={row['exchange']}")
            value: date | None = row.get("trade_date") or row.get("effective_date")
            if value is not None:
                parts.extend((f"year={value.year:04d}", f"month={value.month:02d}"))
            groups["/".join(parts)].append(row)
        files: list[Path] = []
        file_index = 0
        for partition, rows in sorted(groups.items()):
            directory = staging / partition if partition else staging
            directory.mkdir(parents=True, exist_ok=True)
            for offset in range(0, len(rows), self.target_rows):
                chunk = rows[offset : offset + self.target_rows]
                path = directory / f"part-{file_index:05d}.parquet"
                partition_table = pa.Table.from_pylist(chunk, schema=table.schema)
                pq.write_table(partition_table, path, compression="zstd", version="2.6")
                files.append(path)
                file_index += 1
        return files

    def _archive_directory(self, source_root: Path) -> bool:
        assert self.nas_root is not None
        return all(
            self._copy_verified(path, self.nas_root / path.relative_to(self.local_root))
            for path in source_root.rglob("*")
            if path.is_file()
        )

    @staticmethod
    def _copy_verified(source: Path, target: Path) -> bool:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.tmp")
            shutil.copy2(source, temporary)
            if sha256_file(source) != sha256_file(temporary):
                temporary.unlink(missing_ok=True)
                return False
            atomic_replace(temporary, target)
            return True
        except OSError:
            return False
