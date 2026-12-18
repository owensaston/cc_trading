from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from quant.strategy.daily_report import build_daily_report, render_markdown


def _payload() -> bytes:
    as_of = date(2025, 12, 31)
    sessions = [as_of - timedelta(days=60 - index) for index in range(61)]
    instruments = [{
        "instrument_id": "stock-1", "code": "600001", "listed_date": "2020-01-01",
        "is_st": False, "industry": "bank",
    }]
    bars = [{
        "instrument_id": "stock-1", "trade_date": day.isoformat(),
        "close": str(Decimal("10") + Decimal(index) / 100),
        "turnover": "50000000",
    } for index, day in enumerate(sessions)]
    payload = {
        "as_of_date": as_of.isoformat(),
        "trading_dates": [day.isoformat() for day in sessions],
        "instruments": instruments,
        "bars": bars,
        "dividends": [{
            "instrument_id": "stock-1", "announcement_date": "2025-10-01",
            "ex_date": "2025-11-01", "cash_per_share": "0.20",
        }],
        "financials": [{
            "instrument_id": "stock-1", "announcement_date": "2025-10-20",
            "roe": "0.10", "operating_cash_flow": "1000000", "debt_ratio": "0.40",
        }],
        "trading_status": {"stock-1": "trading"},
        "minimum_listing_sessions": 20,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def test_daily_report_is_deterministic_and_explicitly_non_actionable() -> None:
    payload = _payload()
    first = build_daily_report(payload)
    second = build_daily_report(payload)
    assert first == second
    assert first["eligible_count"] == 1
    assert first["signal_status"] == "RESEARCH_CANDIDATES_ONLY"
    assert first["actionable"] is False
    assert first["selected"][0]["code"] == "600001"
    assert "不可执行交易" in render_markdown(first)


def test_daily_report_rejects_future_data() -> None:
    payload = _payload().replace(b'"announcement_date":"2025-10-01"', b'"announcement_date":"2026-01-01"')
    try:
        build_daily_report(payload)
    except ValueError as error:
        assert "future dividend announcement" in str(error)
    else:
        raise AssertionError("future announcement must fail closed")
