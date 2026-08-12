"""Hash-verified, snapshot-scoped market data reader (Python ManifestDataPortal)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from quant.data.models import DatasetName, DataSnapshotManifest, PublishedFile
from quant.data.storage import sha256_file

_REQUIRED_READER_DATASETS = frozenset(
    {
        DatasetName.INSTRUMENTS,
        DatasetName.DAILY_BARS,
        DatasetName.ADJUSTED_DAILY_BARS,
    }
)


class SnapshotReadError(Exception):
    """Structured failure carrying an API-facing error code."""

    def __init__(self, code: str, summary: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(summary)
        self.code = code
        self.summary = summary
        self.details = details or {}


def _member_path(root: Path, member_path: str) -> Path:
    path = (root / member_path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise SnapshotReadError(
            "SNAPSHOT_INTEGRITY_FAILED", "Snapshot member path escapes the data root."
        )
    return path


def _partition_overlaps(relative_path: str, start_date: date, end_date: date) -> bool:
    segments = set(relative_path.replace("\\", "/").split("/"))
    year = next((item[5:] for item in segments if item.startswith("year=")), None)
    month = next((item[6:] for item in segments if item.startswith("month=")), None)
    if year is None or month is None:
        return True
    try:
        covered = date(int(year), int(month), 1)
    except ValueError:
        return True
    window_start = date(start_date.year, start_date.month, 1)
    window_end = date(end_date.year, end_date.month, 1)
    return covered <= window_end and covered >= window_start


class SnapshotMarketReader:
    """Reads market data from one immutable snapshot with full hash verification.

    Mirrors the C++ ManifestDataPortal contract: snapshot manifest hash/identity,
    member manifest hash, per-file SHA-256, allow-listed columns and date pruning.
    """

    def __init__(self, root: Path, manifest: DataSnapshotManifest) -> None:
        self.root = root.resolve()
        self.manifest = manifest
        self._instruments_table: pa.Table | None = None

    def verify_snapshot(self) -> None:
        directory = self.root / "snapshots" / f"snapshot={self.manifest.data_snapshot_id}"
        path = directory / "manifest.json"
        digest_path = directory / "manifest.sha256"
        if not path.is_file() or not digest_path.is_file():
            raise SnapshotReadError("SNAPSHOT_INTEGRITY_FAILED", "Snapshot manifest is missing.")
        if sha256_file(path) != digest_path.read_text(encoding="ascii").split()[0]:
            raise SnapshotReadError("SNAPSHOT_INTEGRITY_FAILED", "Snapshot manifest hash mismatch.")
        try:
            on_disk = DataSnapshotManifest.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except ValueError as error:
            raise SnapshotReadError(
                "SNAPSHOT_INTEGRITY_FAILED", "Snapshot manifest is malformed."
            ) from error
        if on_disk != self.manifest:
            raise SnapshotReadError(
                "SNAPSHOT_INTEGRITY_FAILED", "Snapshot manifest identity mismatch."
            )
        datasets = {member.dataset for member in self.manifest.members}
        if not _REQUIRED_READER_DATASETS.issubset(datasets):
            missing = ", ".join(
                sorted(item.value for item in _REQUIRED_READER_DATASETS - datasets)
            )
            raise SnapshotReadError(
                "SNAPSHOT_INTEGRITY_FAILED", f"Snapshot is missing datasets: {missing}."
            )
        for member in self.manifest.members:
            member_path = _member_path(self.root, member.manifest_relative_path)
            try:
                member_manifest = json.loads(member_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise SnapshotReadError(
                    "SNAPSHOT_INTEGRITY_FAILED",
                    f"Dataset manifest is unreadable for {member.dataset.value}.",
                ) from error
            if sha256_file(member_path) != member.manifest_sha256:
                raise SnapshotReadError(
                    "SNAPSHOT_INTEGRITY_FAILED",
                    f"Dataset manifest hash mismatch for {member.dataset.value}.",
                )
            for item in member_manifest.get("files", []):
                file = PublishedFile.model_validate(item)
                path = _member_path(self.root, file.relative_path)
                if not path.is_file() or sha256_file(path) != file.sha256:
                    raise SnapshotReadError(
                        "SNAPSHOT_INTEGRITY_FAILED",
                        f"Data file hash mismatch for {file.relative_path}.",
                    )

    def instrument(self, instrument_id: str) -> dict[str, Any] | None:
        table = self._instruments()
        rows = table.filter(pc.equal(table["instrument_id"], instrument_id)).to_pylist()
        if not rows:
            return None
        row = rows[0]
        return {
            "instrument_id": row["instrument_id"], "exchange": row["exchange"],
            "local_code": row["local_code"], "name": row["name"],
            "asset_type": row["asset_type"], "is_st": row["is_st"],
        }

    def daily_bars_instruments(self) -> set[str]:
        """Return the instrument IDs that actually have daily bars in this snapshot."""
        table = self._dataset_table(DatasetName.DAILY_BARS, ["instrument_id"])
        return {str(row["instrument_id"]) for row in table.to_pylist()}

    def bars(
        self,
        instrument_id: str,
        start_date: date,
        end_date: date,
        price: str,
    ) -> list[dict[str, Any]]:
        if start_date < self.manifest.start_date or end_date > self.manifest.end_date:
            raise SnapshotReadError(
                "OUTSIDE_SNAPSHOT_RANGE", "Requested window exceeds the snapshot coverage.",
                {"coverage_start": str(self.manifest.start_date),
                 "coverage_end": str(self.manifest.end_date)},
            )
        if start_date > end_date:
            raise SnapshotReadError("INVALID_RANGE", "start_date must be <= end_date.")
        self.verify_snapshot()
        if self.instrument(instrument_id) is None:
            raise SnapshotReadError("INSTRUMENT_NOT_IN_SNAPSHOT",
                                    "The instrument is not part of this snapshot.")

        if price == "actual":
            bars_table = self._dataset_table(
                DatasetName.DAILY_BARS,
                ["instrument_id", "trade_date", "open", "high", "low", "close", "prev_close",
                 "volume", "turnover"],
                start_date, end_date,
            )
            adjusted = False
        else:
            adjusted_table = self._dataset_table(
                DatasetName.ADJUSTED_DAILY_BARS,
                ["instrument_id", "trade_date", "open", "high", "low", "close",
                 "adjustment_factor", "adjustment_policy"],
                start_date, end_date,
            )
            policy_rows = adjusted_table.filter(
                pc.equal(adjusted_table["adjustment_policy"], price)
            )
            if policy_rows.num_rows == 0 and adjusted_table.num_rows > 0:
                raise SnapshotReadError(
                    "ADJUSTMENT_POLICY_UNAVAILABLE",
                    f"The snapshot has no {price} adjusted bars for this instrument.",
                )
            bars_table = policy_rows.select(
                ["instrument_id", "trade_date", "open", "high", "low", "close",
                 "adjustment_factor", "adjustment_policy"]
            )
            volume_table = self._dataset_table(
                DatasetName.DAILY_BARS, ["instrument_id", "trade_date", "volume", "turnover"],
                start_date, end_date,
            )
            adjusted = True

        filtered = bars_table.filter(pc.and_(
            pc.equal(bars_table["instrument_id"], instrument_id),
            pc.and_(
                pc.greater_equal(
                    bars_table["trade_date"], pa.scalar(start_date, type=pa.date32())
                ),
                pc.less_equal(
                    bars_table["trade_date"], pa.scalar(end_date, type=pa.date32())
                ),
            ),
        ))
        rows = sorted(filtered.to_pylist(), key=lambda item: item["trade_date"])
        volume_by_date: dict[str, dict[str, Any]] = {}
        if adjusted:
            volume_rows = volume_table.filter(
                pc.equal(volume_table["instrument_id"], instrument_id)
            ).to_pylist()
            volume_by_date = {str(row["trade_date"]): row for row in volume_rows}

        status_by_date, limits_by_date = self._market_state_maps(
            instrument_id, start_date, end_date
        )
        instrument = self.instrument(instrument_id)
        assert instrument is not None
        items: list[dict[str, Any]] = []
        for row in rows:
            trade_date = str(row["trade_date"])
            limit = limits_by_date.get(trade_date)
            open_value = row["open"]
            limit_hit = "none"
            if limit is not None:
                if open_value >= limit["upper_limit"]:
                    limit_hit = "upper"
                elif open_value <= limit["lower_limit"]:
                    limit_hit = "lower"
            volume_row = volume_by_date.get(trade_date, {})
            item: dict[str, Any] = {
                "trade_date": trade_date,
                "open": str(row["open"]), "high": str(row["high"]),
                "low": str(row["low"]), "close": str(row["close"]),
                "prev_close": str(row["prev_close"]) if row.get("prev_close") is not None else None,
                "volume": int(volume_row.get("volume", row.get("volume", 0))),
                "turnover": str(volume_row.get("turnover") if volume_row else row.get("turnover")),
                "trading_status": status_by_date.get(trade_date, "unknown"),
                "upper_limit": str(limit["upper_limit"]) if limit is not None else None,
                "lower_limit": str(limit["lower_limit"]) if limit is not None else None,
                "limit_hit": limit_hit,
                "is_st": instrument["is_st"],
                "adjustment_factor": str(row["adjustment_factor"]) if adjusted else None,
                "adjustment_policy": str(row["adjustment_policy"]) if adjusted else None,
            }
            items.append(item)
        return items

    def _market_state_maps(
        self, instrument_id: str, start_date: date, end_date: date
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Suspension and price-limit maps; empty when the snapshot lacks them."""
        status_by_date: dict[str, Any] = {}
        limits_by_date: dict[str, Any] = {}
        if self._has_member(DatasetName.TRADING_STATUS):
            status_table = self._dataset_table(
                DatasetName.TRADING_STATUS, ["instrument_id", "trade_date", "status"],
                start_date, end_date,
            )
            status_by_date = {
                str(row["trade_date"]): row["status"]
                for row in status_table.filter(
                    pc.equal(status_table["instrument_id"], instrument_id)
                ).to_pylist()
            }
        if self._has_member(DatasetName.PRICE_LIMITS):
            limits_table = self._dataset_table(
                DatasetName.PRICE_LIMITS,
                ["instrument_id", "trade_date", "upper_limit", "lower_limit"],
                start_date, end_date,
            )
            limits_by_date = {
                str(row["trade_date"]): row
                for row in limits_table.filter(
                    pc.equal(limits_table["instrument_id"], instrument_id)
                ).to_pylist()
            }
        return status_by_date, limits_by_date

    def _has_member(self, dataset: DatasetName) -> bool:
        return any(item.dataset == dataset for item in self.manifest.members)

    def _instruments(self) -> pa.Table:
        if self._instruments_table is None:
            self._instruments_table = self._dataset_table(
                DatasetName.INSTRUMENTS,
                ["instrument_id", "exchange", "local_code", "name", "asset_type", "is_st"],
            )
        return self._instruments_table

    def _dataset_table(
        self, dataset: DatasetName, columns: list[str],
        start_date: date | None = None, end_date: date | None = None,
    ) -> pa.Table:
        member = next(
            (item for item in self.manifest.members if item.dataset == dataset), None
        )
        if member is None:
            raise SnapshotReadError(
                "SNAPSHOT_INTEGRITY_FAILED", f"Snapshot has no {dataset.value} member."
            )
        member_path = _member_path(self.root, member.manifest_relative_path)
        if not member_path.is_file() or sha256_file(member_path) != member.manifest_sha256:
            raise SnapshotReadError(
                "SNAPSHOT_INTEGRITY_FAILED",
                f"Member manifest hash mismatch for {dataset.value}.",
            )
        manifest = json.loads(member_path.read_text(encoding="utf-8"))
        files: list[PublishedFile] = [
            PublishedFile.model_validate(item) for item in manifest.get("files", [])
        ]
        tables: list[pa.Table] = []
        for file in files:
            if (start_date is not None and end_date is not None
                    and not _partition_overlaps(file.relative_path, start_date, end_date)):
                continue
            path = _member_path(self.root, file.relative_path)
            if not path.is_file():
                raise SnapshotReadError("SNAPSHOT_INTEGRITY_FAILED",
                                        f"Missing data file {file.relative_path}.")
            if sha256_file(path) != file.sha256:
                raise SnapshotReadError("SNAPSHOT_INTEGRITY_FAILED",
                                        f"Data file hash mismatch for {file.relative_path}.")
            tables.append(pq.ParquetFile(path).read())
        if not tables:
            raise SnapshotReadError("SNAPSHOT_INTEGRITY_FAILED",
                                    f"Dataset {dataset.value} has no data files.")
        combined = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
        allowed = set(combined.column_names)
        selected = [column for column in columns if column in allowed]
        return combined.select(selected)
