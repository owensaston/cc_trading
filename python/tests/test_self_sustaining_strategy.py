from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from quant.strategy.self_sustaining import (
    BarInput,
    DividendInput,
    FinancialInput,
    InstrumentInput,
    StrategyInputError,
    StrategySnapshot,
    build_strategy,
)


AS_OF = date(2025, 12, 31)
SESSIONS = tuple(AS_OF - timedelta(days=60 - index) for index in range(61))


def _snapshot(*, announcement_date: date = AS_OF) -> StrategySnapshot:
    instruments = tuple(
        InstrumentInput(
            instrument_id=f"id-{index}", code=f"60000{index}",
            listed_date=date(2020, 1, 1), is_st=False, industry="bank",
        )
        for index in range(3)
    )
    bars = tuple(
        BarInput(
            instrument_id=f"id-{index}", trade_date=day,
            close=Decimal(10 + index) + Decimal(offset) / Decimal(100),
            turnover=Decimal("50000000"),
        )
        for index in range(3)
        for offset, day in enumerate(SESSIONS)
    )
    dividends = tuple(
        DividendInput(
            instrument_id=f"id-{index}", announcement_date=announcement_date,
            ex_date=AS_OF - timedelta(days=30), cash_per_share=Decimal(index + 1) / 10,
        )
        for index in range(3)
    )
    financials = tuple(
        FinancialInput(
            instrument_id=f"id-{index}", announcement_date=AS_OF - timedelta(days=10),
            roe=Decimal(index + 1), operating_cash_flow=Decimal(index + 10),
            debt_ratio=Decimal("0.5") - Decimal(index) / 10,
        )
        for index in range(3)
    )
    return StrategySnapshot(
        as_of_date=AS_OF, trading_dates=SESSIONS, instruments=instruments, bars=bars,
        dividends=dividends, financials=financials,
        trading_status={f"id-{index}": "trading" for index in range(3)},
        minimum_listing_sessions=20,
    )


def test_factor_engine_is_deterministic_and_ranks_high_dividend_candidate_first() -> None:
    snapshot = _snapshot()
    first = build_strategy(snapshot)
    second = build_strategy(snapshot)
    assert first == second
    assert first.eligible_count == 3
    assert first.selected[0].instrument_id == "id-2"
    assert first.selected[0].composite_score > first.selected[-1].composite_score


def test_future_announcement_is_rejected_at_snapshot_boundary() -> None:
    with pytest.raises(ValueError, match="future dividend announcement"):
        _snapshot(announcement_date=AS_OF + timedelta(days=1))


def test_st_and_unknown_trading_status_are_excluded() -> None:
    base = _snapshot()
    instruments = list(base.instruments)
    instruments[0] = instruments[0].model_copy(update={"is_st": True})
    statuses = dict(base.trading_status)
    statuses["id-1"] = "unknown"
    snapshot = base.model_copy(update={"instruments": tuple(instruments), "trading_status": statuses})
    result = build_strategy(snapshot)
    assert result.rejected["id-0"] == "ST_SECURITY"
    assert result.rejected["id-1"] == "NOT_TRADING_OR_STATUS_UNKNOWN"
    assert result.eligible_count == 1


def test_missing_recent_turnover_fails_closed() -> None:
    base = _snapshot()
    bars = tuple(row for row in base.bars if not (
        row.instrument_id == "id-0" and row.trade_date == SESSIONS[-1]
    ))
    result = build_strategy(base.model_copy(update={"bars": bars}))
    assert result.rejected["id-0"] == "MISSING_20D_TURNOVER"


def test_candidates_without_trailing_cash_dividends_are_rejected() -> None:
    base = _snapshot()
    dividends = tuple(
        item for item in base.dividends if item.instrument_id != "id-1"
    )
    result = build_strategy(base.model_copy(update={"dividends": dividends}))
    assert result.rejected["id-1"] == "NO_TRAILING_CASH_DIVIDEND"
    assert result.eligible_count == 2
