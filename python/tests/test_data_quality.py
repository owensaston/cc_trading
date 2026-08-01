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
