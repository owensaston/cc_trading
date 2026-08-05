"""Tests for the Gold-layer market-state derivations."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pyarrow as pa

from quant.data.market_state import (
    derive_price_limits,
    derive_trading_status,
    infer_adjustment_factors,
    limit_ratio,
)
from quant.data.models import DatasetName
from quant.data.schemas import schema_for

NOW = datetime.now(UTC)
DATES = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]


def _bars(rows: list[dict]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.DAILY_BARS))


def _instruments(rows: list[dict]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.INSTRUMENTS))


def _calendar(rows: list[dict]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.TRADE_CALENDAR))


def test_limit_ratio_rule_table() -> None:
    assert limit_ratio("600000", "equity", False) == Decimal("0.10")
    assert limit_ratio("000001", "equity", True) == Decimal("0.05")
    assert limit_ratio("300750", "equity", False) == Decimal("0.20")
    assert limit_ratio("688981", "equity", True) == Decimal("0.20")
    assert limit_ratio("920001", "equity", False) == Decimal("0.30")
    assert limit_ratio("830799", "equity", False) == Decimal("0.30")
    assert limit_ratio("510300", "etf", False) == Decimal("0.10")


def test_derive_price_limits_rounds_to_cent_and_skips_missing_prev_close() -> None:
    bars = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "equity",
         "trade_date": DATES[0], "open": Decimal("10.0000"), "high": Decimal("10.0000"),
         "low": Decimal("10.0000"), "close": Decimal("10.0000"), "prev_close": None,
         "volume": 100, "turnover": Decimal("1000.0000"), "source": "test",
         "ingested_at_utc": NOW},
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "equity",
         "trade_date": DATES[1], "open": Decimal("10.5000"), "high": Decimal("10.5000"),
         "low": Decimal("10.5000"), "close": Decimal("10.5000"), "prev_close": Decimal("10.0000"),
         "volume": 100, "turnover": Decimal("1000.0000"), "source": "test",
         "ingested_at_utc": NOW},
        {"instrument_id": "id-st", "exchange": "SZSE", "asset_type": "equity",
         "trade_date": DATES[1], "open": Decimal("5.0000"), "high": Decimal("5.0000"),
         "low": Decimal("5.0000"), "close": Decimal("5.0000"), "prev_close": Decimal("5.0000"),
         "volume": 100, "turnover": Decimal("1000.0000"), "source": "test",
         "ingested_at_utc": NOW},
    ])
    instruments = _instruments([
        {"instrument_id": "id-1", "exchange": "SSE", "local_code": "600000", "name": "a",
         "asset_type": "equity", "listed_date": date(2000, 1, 1), "delisted_date": None,
         "is_st": False, "source": "test", "ingested_at_utc": NOW},
        {"instrument_id": "id-st", "exchange": "SZSE", "local_code": "000656", "name": "b",
         "asset_type": "equity", "listed_date": date(2000, 1, 1), "delisted_date": None,
         "is_st": True, "source": "test", "ingested_at_utc": NOW},
    ])

    limits = derive_price_limits(bars, instruments)
    rows = limits.to_pylist()

    assert len(rows) == 2
    main = next(row for row in rows if row["instrument_id"] == "id-1")
    assert main["upper_limit"] == Decimal("11.0000")
    assert main["lower_limit"] == Decimal("9.0000")
    st = next(row for row in rows if row["instrument_id"] == "id-st")
    assert st["upper_limit"] == Decimal("5.2500")
    assert st["lower_limit"] == Decimal("4.7500")
    assert all(row["rule_version"] == "cn-2024-v1" for row in rows)


def test_derive_trading_status_marks_missing_bar_days_suspended() -> None:
    bars = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "equity",
         "trade_date": DATES[0], "open": Decimal("10.0000"), "high": Decimal("10.0000"),
         "low": Decimal("10.0000"), "close": Decimal("10.0000"), "prev_close": Decimal("9.9000"),
         "volume": 100, "turnover": Decimal("1000.0000"), "source": "test",
         "ingested_at_utc": NOW},
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "equity",
         "trade_date": DATES[2], "open": Decimal("10.0000"), "high": Decimal("10.0000"),
         "low": Decimal("10.0000"), "close": Decimal("10.0000"), "prev_close": Decimal("10.0000"),
         "volume": 100, "turnover": Decimal("1000.0000"), "source": "test",
         "ingested_at_utc": NOW},
    ])
    instruments = _instruments([
        {"instrument_id": "id-1", "exchange": "SSE", "local_code": "600000", "name": "a",
         "asset_type": "equity", "listed_date": date(2024, 1, 1), "delisted_date": None,
         "is_st": False, "source": "test", "ingested_at_utc": NOW},
        {"instrument_id": "id-late", "exchange": "SSE", "local_code": "600001", "name": "b",
         "asset_type": "equity", "listed_date": date(2024, 1, 3), "delisted_date": None,
         "is_st": False, "source": "test", "ingested_at_utc": NOW},
    ])
    calendar = _calendar([
        {"exchange": "SSE", "trade_date": day, "is_open": True, "source": "test",
         "ingested_at_utc": NOW}
        for day in DATES
    ])

    statuses = derive_trading_status(bars, instruments, calendar).to_pylist()

    by_date = {row["trade_date"]: row["status"] for row in statuses}
    assert by_date[DATES[0]] == "trading"
    assert by_date[DATES[1]] == "suspended"
    assert by_date[DATES[2]] == "trading"
    assert {row["instrument_id"] for row in statuses} == {"id-1"}


def test_infer_adjustment_factors_uses_last_common_close_ratio() -> None:
    real = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[0], "open": Decimal("4.0000"), "high": Decimal("4.0000"),
         "low": Decimal("4.0000"), "close": Decimal("4.0000"), "prev_close": None,
         "volume": 100, "turnover": Decimal("400.0000"), "source": "test",
         "ingested_at_utc": NOW},
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[1], "open": Decimal("4.0000"), "high": Decimal("4.0000"),
         "low": Decimal("4.0000"), "close": Decimal("4.0000"), "prev_close": Decimal("4.0000"),
         "volume": 100, "turnover": Decimal("400.0000"), "source": "test",
         "ingested_at_utc": NOW},
    ])
    adjusted = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[0], "open": Decimal("3.6000"), "high": Decimal("3.6000"),
         "low": Decimal("3.6000"), "close": Decimal("3.6000"), "prev_close": None,
         "volume": 100, "turnover": Decimal("360.0000"), "source": "test",
         "ingested_at_utc": NOW},
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[1], "open": Decimal("3.6000"), "high": Decimal("3.6000"),
         "low": Decimal("3.6000"), "close": Decimal("3.6000"), "prev_close": Decimal("3.6000"),
         "volume": 100, "turnover": Decimal("360.0000"), "source": "test",
         "ingested_at_utc": NOW},
    ])

    factors = infer_adjustment_factors(real, adjusted, factor_type="qfq").to_pylist()

    assert len(factors) == 1
    assert factors[0]["effective_date"] == DATES[1]
    assert factors[0]["factor"] == Decimal("0.9000000000")
    assert factors[0]["factor_type"] == "qfq"


def test_infer_adjustment_factors_quantizes_non_terminating_division() -> None:
    real = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[1], "open": Decimal("4.0000"), "high": Decimal("4.0000"),
         "low": Decimal("4.0000"), "close": Decimal("4.0000"), "prev_close": Decimal("4.0000"),
         "volume": 100, "turnover": Decimal("400.0000"), "source": "test",
         "ingested_at_utc": NOW},
    ])
    adjusted = _bars([
        {"instrument_id": "id-1", "exchange": "SSE", "asset_type": "etf",
         "trade_date": DATES[1], "open": Decimal("3.3333"), "high": Decimal("3.3333"),
         "low": Decimal("3.3333"), "close": Decimal("3.3333"), "prev_close": Decimal("3.3333"),
         "volume": 100, "turnover": Decimal("333.3300"), "source": "test",
         "ingested_at_utc": NOW},
    ])

    factors = infer_adjustment_factors(real, adjusted, factor_type="qfq").to_pylist()

    assert factors[0]["factor"] == Decimal("0.8333250000")
