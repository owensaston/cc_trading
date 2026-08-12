"""Exact, immutable multi-source reconciliation for published Parquet versions."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal, cast

import pyarrow as pa
import pyarrow.parquet as pq
from uuid6 import uuid7

from quant.data.metadata import MetadataRepository
from quant.data.models import (
    DataReconciliationFinding,
    DataReconciliationRun,
    DatasetManifest,
    DatasetName,
)

CRITICAL_FIELDS: dict[DatasetName, tuple[str, ...]] = {
    DatasetName.DAILY_BARS: ("open", "high", "low", "close", "volume", "turnover"),
    DatasetName.ADJUSTED_DAILY_BARS: ("open", "high", "low", "close", "adjustment_factor"),
    DatasetName.TRADING_STATUS: ("status",),
    DatasetName.PRICE_LIMITS: ("upper_limit", "lower_limit"),
    DatasetName.INSTRUMENTS: ("exchange", "local_code"),
    DatasetName.TRADE_CALENDAR: ("is_open",),
    DatasetName.ADJUSTMENT_FACTORS: ("factor",),
}


def _manifest_sha256(root: Path, manifest: DatasetManifest) -> str:
    path = (
        root
        / "manifests"
        / f"dataset={manifest.dataset.value}"
        / f"version={manifest.data_version}"
        / "manifest.json"
    )
    if not path.is_file():
        raise ValueError("DATA_MANIFEST_MISSING")
    digest_path = path.with_name("manifest.sha256")
    expected = digest_path.read_text(encoding="ascii").split()[0] if digest_path.is_file() else ""
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected and expected != actual:
        raise ValueError("DATA_MANIFEST_HASH_MISMATCH")
    return actual


def _read_manifest_rows(root: Path, manifest: DatasetManifest) -> list[dict[str, Any]]:
    tables = [pq.read_table(root / item.relative_path) for item in manifest.files]
    if not tables:
        return []
    table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
    return cast(list[dict[str, Any]], table.to_pylist())


def _key(dataset: DatasetName, row: dict[str, Any]) -> str:
    date_field = "trade_date" if "trade_date" in row else "effective_date"
    if dataset == DatasetName.INSTRUMENTS:
        values = (row.get("exchange"), row.get("local_code"))
    elif dataset == DatasetName.TRADE_CALENDAR:
        values = (row.get("exchange"), row.get(date_field))
    else:
        values = (row.get("instrument_id"), row.get(date_field))
    return "|".join(str(value) for value in values)


def _canonical(value: Any, field: str) -> str:
    if value is None:
        return "null"
    if isinstance(value, Decimal):
        scale = (
            "0.0000000000" if field in {"factor", "adjustment_factor", "share_ratio"} else "0.0000"
        )
        return format(value.quantize(Decimal(scale), rounding=ROUND_HALF_UP), "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def reconcile_versions(
    root: Path,
    repository: MetadataRepository,
    *,
    dataset: DatasetName,
    primary_version_id: str,
    secondary_version_id: str,
    start_date: date,
    end_date: date,
    reconciliation_id: str | None = None,
) -> DataReconciliationRun:
    if start_date > end_date or primary_version_id == secondary_version_id:
        raise ValueError("INVALID_RECONCILIATION_REQUEST")
    primary = repository.get(primary_version_id)
    secondary = repository.get(secondary_version_id)
    if (
        primary is None
        or secondary is None
        or primary.dataset != dataset
        or secondary.dataset != dataset
    ):
        raise ValueError("DATA_VERSION_NOT_FOUND")
    if primary.status != "published" or secondary.status != "published":
        raise ValueError("DATA_VERSION_NOT_PUBLISHED")
    primary_rows = _read_manifest_rows(root, primary)
    secondary_rows = _read_manifest_rows(root, secondary)
    primary_map = {
        _key(dataset, row): row for row in primary_rows if _row_in_window(row, start_date, end_date)
    }
    secondary_map = {
        _key(dataset, row): row
        for row in secondary_rows
        if _row_in_window(row, start_date, end_date)
    }
    findings: list[DataReconciliationFinding] = []
    critical = set(CRITICAL_FIELDS.get(dataset, ()))
    common_keys = sorted(set(primary_map) | set(secondary_map))
    for row_key in common_keys:
        left, right = primary_map.get(row_key), secondary_map.get(row_key)
        if left is None or right is None:
            findings.append(
                DataReconciliationFinding(
                    finding_id=str(uuid7()),
                    reconciliation_id=reconciliation_id or "pending",
                    row_key=row_key,
                    field="__row__",
                    severity="critical",
                    primary_value="present" if left is not None else "missing",
                    secondary_value="present" if right is not None else "missing",
                    message="Primary and secondary versions do not contain the same key.",
                )
            )
            continue
        for field in sorted(set(left) & set(right)):
            if field in {"source", "source_revision", "ingested_at_utc"}:
                continue
            left_value, right_value = (
                _canonical(left[field], field),
                _canonical(right[field], field),
            )
            if left_value == right_value:
                continue
            findings.append(
                DataReconciliationFinding(
                    finding_id=str(uuid7()),
                    reconciliation_id=reconciliation_id or "pending",
                    row_key=row_key,
                    field=field,
                    severity="critical" if field in critical else "warning",
                    primary_value=left_value,
                    secondary_value=right_value,
                    message="Exact normalized values differ between data sources.",
                )
            )
    actual_id = reconciliation_id or str(uuid7())
    findings = [item.model_copy(update={"reconciliation_id": actual_id}) for item in findings]
    critical_count = sum(item.severity == "critical" for item in findings)
    warning_count = sum(item.severity == "warning" for item in findings)
    status = "blocked" if critical_count else ("warning" if warning_count else "passed")
    payload = {
        "dataset": dataset.value,
        "primary": primary_version_id,
        "secondary": secondary_version_id,
        "window": [start_date.isoformat(), end_date.isoformat()],
        "findings": [item.model_dump(mode="json") for item in findings],
    }
    result_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return DataReconciliationRun(
        reconciliation_id=actual_id,
        dataset=dataset,
        start_date=start_date,
        end_date=end_date,
        primary_version_id=primary_version_id,
        secondary_version_id=secondary_version_id,
        primary_manifest_sha256=_manifest_sha256(root, primary),
        secondary_manifest_sha256=_manifest_sha256(root, secondary),
        compared_row_count=len(common_keys),
        critical_conflict_count=critical_count,
        warning_count=warning_count,
        result_sha256=result_hash,
        status=cast(Literal["passed", "blocked", "warning"], status),
        created_at_utc=datetime.now(UTC),
        findings=tuple(findings),
    )


def _row_in_window(row: dict[str, Any], start_date: date, end_date: date) -> bool:
    value = row.get("trade_date") or row.get("effective_date")
    if value is None:
        return True
    if isinstance(value, datetime):
        value = value.date()
    return start_date <= value <= end_date
