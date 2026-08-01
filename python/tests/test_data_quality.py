from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pyarrow as pa

from quant.data.models import DatasetName, QualitySeverity
from quant.data.quality import validate_table
from quant.data.schemas import schema_for


def test_duplicate_primary_key_and_unknown_trade_date_fail_quality_gate() -> None:
    row = {
        "instrument_id": "018f0000-0000-7000-8000-000000000001",
        "exchange": "SSE",
        "asset_type": "equity",
        "trade_date": date(2024, 1, 2),
        "open": Decimal("10.0000"),
        "high": Decimal("10.5000"),
        "low": Decimal("9.9000"),
        "close": Decimal("10.2000"),
        "prev_close": Decimal("9.9800"),
        "volume": 100,
        "turnover": Decimal("1020.0000"),
        "source": "fixture",
        "source_revision": None,
        "ingested_at_utc": datetime(2024, 1, 3, tzinfo=UTC),
    }
    table = pa.Table.from_pylist([row, row], schema=schema_for(DatasetName.DAILY_BARS))

    report = validate_table(
        DatasetName.DAILY_BARS,
        table,
        "fingerprint",
        known_trade_dates={date(2024, 1, 3)},
    )

    assert not report.publishable
    assert {finding.rule for finding in report.findings} == {
        "unique_primary_key",
        "known_trade_date",
    }
    assert all(finding.severity == QualitySeverity.ERROR for finding in report.findings)


def test_empty_collection_cannot_be_published() -> None:
    table = pa.Table.from_pylist([], schema=schema_for(DatasetName.TRADE_CALENDAR))

    report = validate_table(DatasetName.TRADE_CALENDAR, table, "empty")

    assert not report.publishable
    assert report.findings[0].rule == "non_empty_dataset"


def test_status_limits_and_schema_contract_are_enforced() -> None:
    common = {
        "instrument_id": "018f0000-0000-7000-8000-000000000001",
        "exchange": "SSE",
        "asset_type": "equity",
        "trade_date": date(2024, 1, 2),
        "source": "fixture",
        "ingested_at_utc": datetime(2024, 1, 3, tzinfo=UTC),
    }
    status = pa.Table.from_pylist(
        [{**common, "status": "invalid"}],
        schema=schema_for(DatasetName.TRADING_STATUS),
    )
    limits = pa.Table.from_pylist(
        [
            {
                **common,
                "upper_limit": Decimal("9.0000"),
                "lower_limit": Decimal("10.0000"),
                "rule_version": "fixture",
            }
        ],
        schema=schema_for(DatasetName.PRICE_LIMITS),
    )

    status_report = validate_table(DatasetName.TRADING_STATUS, status, "status")
    limits_report = validate_table(DatasetName.PRICE_LIMITS, limits, "limits")
    wrong_schema = validate_table(DatasetName.TRADING_STATUS, status.drop(["source"]), "bad")

    assert {item.rule for item in status_report.findings} == {"trading_status_enum"}
    assert {item.rule for item in limits_report.findings} == {"price_limit_bounds"}
    assert wrong_schema.findings[0].severity == QualitySeverity.FATAL


def test_instrument_window_and_coverage_drop_are_series_scoped_inputs() -> None:
    row = {
        "instrument_id": "018f0000-0000-7000-8000-000000000001",
        "exchange": "SSE",
        "asset_type": "equity",
        "trade_date": date(2024, 1, 2),
        "open": Decimal("10.0000"),
        "high": Decimal("10.5000"),
        "low": Decimal("9.9000"),
        "close": Decimal("10.2000"),
        "prev_close": Decimal("9.9800"),
        "volume": 100,
        "turnover": Decimal("1020.0000"),
        "source": "fixture",
        "source_revision": None,
        "ingested_at_utc": datetime(2024, 1, 3, tzinfo=UTC),
    }
    table = pa.Table.from_pylist([row], schema=schema_for(DatasetName.DAILY_BARS))

    report = validate_table(
        DatasetName.DAILY_BARS,
        table,
        "fingerprint",
        previous_row_count=2,
        instrument_validity={row["instrument_id"]: (date(2024, 1, 3), None)},
    )

    assert {item.rule for item in report.findings} == {
        "coverage_row_count_drop",
        "instrument_effective_window",
    }
    assert not report.publishable
