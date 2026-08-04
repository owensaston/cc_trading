"""Native regression: snapshots without trading_status/price_limits backtest fine."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quant.backtest import BacktestRequest, SmaTrendStrategy, run
from quant.data.models import (
    DatasetManifest,
    DatasetName,
    DataSnapshotManifest,
    PublishedFile,
    QualityReport,
    SnapshotMember,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
NATIVE_AVAILABLE = importlib.util.find_spec("quant._quant_core") is not None

pytestmark = pytest.mark.skipif(
    not NATIVE_AVAILABLE,
    reason="Native extension is required.",
)

INSTRUMENT = "600000.SSE"
DATES = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5),
         date(2024, 1, 8)]
SNAPSHOT_ID = "019f0000-0000-7000-8000-0000000000aa"


def _price(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def _schema(dataset: DatasetName) -> pa.Schema:
    from quant.data.schemas import PRICE, UTC_TIMESTAMP

    if dataset == DatasetName.INSTRUMENTS:
        return pa.schema([
            ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
            ("local_code", pa.string(), False), ("name", pa.string(), False),
            ("asset_type", pa.string(), False), ("listed_date", pa.date32(), True),
            ("delisted_date", pa.date32(), True), ("is_st", pa.bool_(), False),
            ("source", pa.string(), False), ("ingested_at_utc", UTC_TIMESTAMP, False),
        ])
    if dataset == DatasetName.TRADE_CALENDAR:
        return pa.schema([
            ("exchange", pa.string(), False), ("trade_date", pa.date32(), False),
            ("is_open", pa.bool_(), False), ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ])
    if dataset == DatasetName.DAILY_BARS:
        return pa.schema([
            ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
            ("open", PRICE, False), ("high", PRICE, False), ("low", PRICE, False),
            ("close", PRICE, False), ("prev_close", PRICE, True), ("volume", pa.int64(), False),
            ("turnover", pa.decimal128(24, 4), False), ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ])
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
        ("open", pa.decimal128(24, 4), False), ("high", pa.decimal128(24, 4), False),
        ("low", pa.decimal128(24, 4), False), ("close", pa.decimal128(24, 4), False),
        ("adjustment_factor", pa.decimal128(24, 10), False),
        ("adjustment_policy", pa.string(), False),
        ("source_data_version", pa.string(), False), ("factor_data_version", pa.string(), False),
    ])


def _build_snapshot(root: Path) -> None:
    from uuid6 import uuid7

    now = datetime.now(UTC)
    members: list[SnapshotMember] = []
    datasets = [
        (DatasetName.INSTRUMENTS, [
            {"instrument_id": INSTRUMENT, "exchange": "SSE", "local_code": "600000",
             "name": "synthetic", "asset_type": "equity", "listed_date": date(2000, 1, 1),
             "delisted_date": None, "is_st": False, "source": "synthetic",
             "ingested_at_utc": now},
        ], None),
        (DatasetName.TRADE_CALENDAR, [
            {"exchange": "SSE", "trade_date": day, "is_open": True, "source": "synthetic",
             "ingested_at_utc": now}
            for day in DATES
        ], (DATES[0], DATES[-1])),
        (DatasetName.DAILY_BARS, [
            {"instrument_id": INSTRUMENT, "exchange": "SSE", "asset_type": "equity",
             "trade_date": day, "open": _price(4.0 + index * 0.05),
             "high": _price(4.0 + index * 0.06), "low": _price(3.9 + index * 0.05),
             "close": _price(4.0 + index * 0.05), "prev_close": _price(3.9 + index * 0.05),
             "volume": 1000, "turnover": _price(4000 + index), "source": "synthetic",
             "ingested_at_utc": now}
            for index, day in enumerate(DATES)
        ], (DATES[0], DATES[-1])),
        (DatasetName.ADJUSTED_DAILY_BARS, [
            {"instrument_id": INSTRUMENT, "exchange": "SSE", "asset_type": "equity",
             "trade_date": day, "open": _price(4.0 + index * 0.05),
             "high": _price(4.0 + index * 0.06), "low": _price(3.9 + index * 0.05),
             "close": _price(4.0 + index * 0.05), "adjustment_factor": Decimal("1.0000000000"),
             "adjustment_policy": "qfq", "source_data_version": "v1",
             "factor_data_version": "v1"}
            for index, day in enumerate(DATES)
        ], (DATES[0], DATES[-1])),
    ]
    for dataset, rows, coverage in datasets:
        version_id = str(uuid7())
        directory = (
            root / "silver" if dataset != DatasetName.ADJUSTED_DAILY_BARS else root / "gold"
        ) / f"dataset={dataset.value}" / f"version={version_id}"
        directory.mkdir(parents=True)
        table = pa.Table.from_pylist(rows, schema=_schema(dataset))
        path = directory / "part-00000.parquet"
        pq.write_table(table, path, compression="zstd")
        manifest = DatasetManifest(
            dataset=dataset, data_version=version_id, status="published", source=("synthetic",),
            source_query_window={},
            canonical_schema_version=f"{dataset.value.replace('_', '-')}/1.0",
            created_at_utc=now, published_at_utc=now, producer_git_sha="test",
            producer_code_hash="test", row_count=len(rows), instrument_count=1,
            min_trade_date=coverage[0] if coverage else None,
            max_trade_date=coverage[1] if coverage else None,
            files=(PublishedFile(
                relative_path=path.relative_to(root).as_posix(),
                sha256=__import__("quant.data.storage", fromlist=["sha256_file"]).sha256_file(path),
                row_count=len(rows), size_bytes=path.stat().st_size,
            ),),
            quality_report=QualityReport(
                result="passed", findings=(), row_count=len(rows), content_fingerprint="test"
            ),
            archive_status="not_configured",
        )
        manifest_dir = root / "manifests" / f"dataset={dataset.value}" / f"version={version_id}"
        manifest_dir.mkdir(parents=True)
        payload = manifest.model_dump_json(indent=2).encode("utf-8")
        (manifest_dir / "manifest.json").write_bytes(payload)
        (manifest_dir / "manifest.sha256").write_text(
            hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
        )
        members.append(SnapshotMember(
            dataset=dataset, data_version=version_id,
            manifest_relative_path=(manifest_dir / "manifest.json").relative_to(root).as_posix(),
            manifest_sha256=hashlib.sha256(payload).hexdigest(),
            min_trade_date=coverage[0] if coverage else None,
            max_trade_date=coverage[1] if coverage else None,
        ))
    snapshot = DataSnapshotManifest(
        data_snapshot_id=SNAPSHOT_ID, created_at_utc=now,
        start_date=DATES[0], end_date=DATES[-1], members=tuple(members),
    )
    snapshot_dir = root / "snapshots" / f"snapshot={SNAPSHOT_ID}"
    snapshot_dir.mkdir(parents=True)
    payload = snapshot.model_dump_json(indent=2).encode("utf-8")
    (snapshot_dir / "manifest.json").write_bytes(payload)
    (snapshot_dir / "manifest.sha256").write_text(
        hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
    )


def _request() -> BacktestRequest:
    return BacktestRequest(
        data_snapshot_id=SNAPSHOT_ID,
        strategy_snapshot={"name": "sma_20_60", "version": "1.0"},
        universe=(INSTRUMENT,),
        start_date=DATES[0],
        end_date=DATES[-1],
        execution_rule_version="cn-2024-v1",
        fee_version="cn-2024-v1",
        slippage={"buy": "0.0000000000", "sell": "0.0000000000"},
        max_participation_rate=Decimal("0.1000000000"),
        risk_config={},
        initial_cash=Decimal("200000.0000"),
        random_seed=42,
    )


def test_minimal_snapshot_without_market_state_backtests(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    _build_snapshot(data_root)

    result = run(
        _request(),
        SmaTrendStrategy(INSTRUMENT),
        data_root=data_root,
        artifact_root=tmp_path / "artifacts",
    )

    assert result.experiment_id.startswith("exp-")
    assert len(result.deterministic_result_hash) == 64
    manifest_path = (
        tmp_path / "artifacts" / "experiments" / result.experiment_id / "manifest.json"
    )
    assert manifest_path.is_file()
    manifest = json.loads(
        (tmp_path / "artifacts" / "experiments" / result.experiment_id / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["data_snapshot_id"] == SNAPSHOT_ID
