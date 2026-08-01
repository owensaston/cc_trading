"""Generate the immutable offline M3 Parquet snapshot; generated files stay out of Git."""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa

from quant.data.metadata import InMemoryMetadataRepository
from quant.data.models import DatasetName, QualityReport
from quant.data.normalization import content_fingerprint
from quant.data.schemas import schema_for
from quant.data.snapshots import DataSnapshotService
from quant.data.storage import DataLakePublisher

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / "tools" / "fixtures" / "m3" / "spec.json"


def trading_days(start: date, count: int) -> list[date]:
    result: list[date] = []
    value = start
    while len(result) < count:
        if value.weekday() < 5:
            result.append(value)
        value += timedelta(days=1)
    return result


def _price(base: Decimal, index: int, *, trend: bool) -> Decimal:
    if trend and index >= 40:
        return (base + Decimal(index - 39) * Decimal("0.0200")).quantize(Decimal("0.0001"))
    return (base + Decimal(index % 5 - 2) * Decimal("0.0050")).quantize(Decimal("0.0001"))


def build_rows(spec: dict[str, Any]) -> dict[DatasetName, list[dict[str, Any]]]:
    dates = trading_days(date.fromisoformat(spec["start_date"]), int(spec["trading_days"]))
    now = datetime(2024, 5, 1, tzinfo=UTC)
    rows: dict[DatasetName, list[dict[str, Any]]] = {dataset: [] for dataset in DatasetName}
    for instrument in spec["instruments"]:
        code, exchange = instrument["symbol"].split(".")
        rows[DatasetName.INSTRUMENTS].append(
            {
                "instrument_id": instrument["instrument_id"],
                "exchange": exchange,
                "local_code": code,
                "name": instrument["symbol"],
                "asset_type": instrument["asset_type"],
                "listed_date": date(2000, 1, 1),
                "delisted_date": None,
                "is_st": code == "000001",
                "source": "m3-fixture",
                "ingested_at_utc": now,
            }
        )
    for exchange in ("SSE", "SZSE"):
        for value in dates:
            rows[DatasetName.TRADE_CALENDAR].append(
                {
                    "exchange": exchange,
                    "trade_date": value,
                    "is_open": True,
                    "source": "m3-fixture",
                    "ingested_at_utc": now,
                }
            )
    scenarios = spec["scenarios"]
    for instrument_index, instrument in enumerate(spec["instruments"]):
        _, exchange = instrument["symbol"].split(".")
        base = Decimal("10.0000") if instrument["asset_type"] == "equity" else Decimal("3.5000")
        previous = base
        for index, value in enumerate(dates):
            close = _price(base, index, trend=instrument["symbol"] == "510300.SSE")
            open_price = previous
            upper = (previous * Decimal("1.10")).quantize(Decimal("0.0001"))
            lower = (previous * Decimal("0.90")).quantize(Decimal("0.0001"))
            if instrument["symbol"] == "510300.SSE" and index == scenarios["limit_up_day"]:
                open_price = upper
            if instrument["symbol"] == "510300.SSE" and index == scenarios["limit_down_day"]:
                open_price = lower
            high = max(open_price, close) + Decimal("0.0100")
            low = min(open_price, close) - Decimal("0.0100")
            volume = (
                scenarios["partial_fill_previous_volume"]
                if instrument["symbol"] == "510300.SSE" and index == 67
                else 1_000_000 + instrument_index * 100_000
            )
            common = {
                "instrument_id": instrument["instrument_id"],
                "exchange": exchange,
                "asset_type": instrument["asset_type"],
                "trade_date": value,
            }
            rows[DatasetName.DAILY_BARS].append(
                {
                    **common,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "close": close,
                    "prev_close": previous,
                    "volume": volume,
                    "turnover": (close * volume).quantize(Decimal("0.0001")),
                    "source": "m3-fixture",
                    "source_revision": "1",
                    "ingested_at_utc": now,
                }
            )
            rows[DatasetName.ADJUSTED_DAILY_BARS].append(
                {
                    **common,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "close": close,
                    "adjustment_factor": Decimal("1.0000000000"),
                    "adjustment_policy": "qfq",
                    "source_data_version": "fixture-daily",
                    "factor_data_version": "fixture-factor",
                }
            )
            status = (
                "suspended"
                if instrument["symbol"] == "510300.SSE" and index == scenarios["suspension_day"]
                else "trading"
            )
            rows[DatasetName.TRADING_STATUS].append(
                {**common, "status": status, "source": "m3-fixture", "ingested_at_utc": now}
            )
            rows[DatasetName.PRICE_LIMITS].append(
                {
                    **common,
                    "upper_limit": upper,
                    "lower_limit": lower,
                    "rule_version": "cn-2024-v1",
                    "source": "m3-fixture",
                    "ingested_at_utc": now,
                }
            )
            previous = close
    etf = spec["instruments"][2]
    rows[DatasetName.CORPORATE_ACTIONS] = [
        {
            "instrument_id": etf["instrument_id"],
            "exchange": "SSE",
            "asset_type": "etf",
            "effective_date": dates[scenarios["cash_dividend_day"]],
            "action_type": "cash_dividend",
            "cash_per_share": Decimal("0.0500"),
            "share_ratio": None,
            "source": "m3-fixture",
            "ingested_at_utc": now,
        },
        {
            "instrument_id": etf["instrument_id"],
            "exchange": "SSE",
            "asset_type": "etf",
            "effective_date": dates[scenarios["share_ratio_day"]],
            "action_type": "share_ratio",
            "cash_per_share": None,
            "share_ratio": Decimal("1.1000000000"),
            "source": "m3-fixture",
            "ingested_at_utc": now,
        },
    ]
    return rows


def generate(output: Path) -> str:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    output = output.resolve()
    allowed_root = (REPO_ROOT / ".tools" / "fixtures" / "m3").resolve()
    if not output.is_relative_to(allowed_root) or output == allowed_root:
        raise ValueError(f"Fixture output must be a child of {allowed_root}.")
    if output.exists():
        shutil.rmtree(output)
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(output, repository, target_rows=100)
    versions: dict[DatasetName, str] = {}
    rows = build_rows(spec)
    for dataset in (
        DatasetName.INSTRUMENTS,
        DatasetName.TRADE_CALENDAR,
        DatasetName.DAILY_BARS,
        DatasetName.ADJUSTED_DAILY_BARS,
        DatasetName.TRADING_STATUS,
        DatasetName.PRICE_LIMITS,
        DatasetName.CORPORATE_ACTIONS,
    ):
        table = pa.Table.from_pylist(rows[dataset], schema=schema_for(dataset))
        fingerprint = content_fingerprint(rows[dataset])
        manifest = publisher.publish(
            dataset=dataset,
            table=table,
            quality_report=QualityReport(
                result="passed", findings=(), row_count=table.num_rows,
                content_fingerprint=fingerprint,
            ),
            sources=("m3-fixture",),
            source_query_window={"fixture_version": spec["fixture_version"]},
            producer_git_sha="fixture",
            producer_code_hash="fixture-v1",
            request_key=f"m3-{dataset.value}",
            series_key=f"m3-{dataset.value}",
        )
        versions[dataset] = manifest.data_version
    dates = trading_days(date.fromisoformat(spec["start_date"]), int(spec["trading_days"]))
    snapshot = DataSnapshotService(output, repository).create(
        versions,
        start_date=dates[0],
        end_date=dates[-1],
        snapshot_id=spec["data_snapshot_id"],
    )
    (output / "snapshot-id.txt").write_text(snapshot.data_snapshot_id + "\n", encoding="ascii")
    request = {
        "request_schema_version": "1.1",
        "data_snapshot_id": snapshot.data_snapshot_id,
        "strategy_snapshot": {"name": "sma_20_60", "version": "1.0"},
        "universe": [spec["instruments"][2]["instrument_id"]],
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "execution_rule_version": "cn-2024-v1",
        "fee_version": "cn-2024-v1",
        "slippage": {"buy": "0.0000000000", "sell": "0.0000000000"},
        "max_participation_rate": "0.1000000000",
        "risk_config": {},
        "initial_cash": "200000.0000",
        "random_seed": 42,
    }
    (output / "backtest-request.json").write_text(
        json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    return snapshot.data_snapshot_id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path(".tools/fixtures/m3/generated"))
    args = parser.parse_args()
    print(json.dumps({"data_snapshot_id": generate(args.output), "output": str(args.output)}))


if __name__ == "__main__":
    main()
