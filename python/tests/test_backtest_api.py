from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from quant.backtest import BacktestRequest, SmaTrendStrategy


class Context:
    current_date = 20240430
    total_equity = "200000.0000"

    def __init__(self, values: list[str]) -> None:
        self.values = values

    def history(self, instrument_id: str) -> list[str]:
        assert instrument_id == "510300.SSE"
        return self.values


def test_python_sma_matches_strict_20_60_semantics() -> None:
    strategy = SmaTrendStrategy("510300.SSE")
    assert strategy.on_after_close(Context(["1.0000"] * 59)).positions == ()
    assert strategy.on_after_close(Context(["1.0000"] * 60)).positions == ()

    target = strategy.on_after_close(Context(["1.0000"] * 40 + ["2.0000"] * 20))
    assert target.positions[0].instrument_id == "510300.SSE"
    assert target.positions[0].weight == Decimal("1")


def test_backtest_request_serializes_accounting_values_as_decimal_strings() -> None:
    request = BacktestRequest(
        data_snapshot_id="snapshot-1",
        strategy_snapshot={"name": "sma_20_60", "version": "1.0"},
        universe=("510300.SSE",),
        start_date=date(2024, 1, 2),
        end_date=date(2024, 4, 30),
        execution_rule_version="cn-2024-v1",
        fee_version="cn-2024-v1",
        max_participation_rate=Decimal("0.1"),
        risk_config={},
        initial_cash=Decimal("200000"),
        random_seed=42,
    )
    payload = request.model_dump_json()
    assert '"initial_cash":"200000.0000"' in payload
    assert '"max_participation_rate":"0.1000000000"' in payload


def test_invalid_sma_windows_are_rejected() -> None:
    with pytest.raises(ValueError, match="0 < short < long"):
        SmaTrendStrategy("510300.SSE", 60, 20)


def test_backtest_request_rejects_non_point_in_time_safe_boundaries() -> None:
    with pytest.raises(ValueError, match="start_date"):
        BacktestRequest(
            data_snapshot_id="snapshot-1",
            strategy_snapshot={"name": "sma_20_60", "version": "1.0"},
            universe=("510300.SSE",),
            start_date=date(2024, 2, 1),
            end_date=date(2024, 1, 1),
            execution_rule_version="cn-2024-v1",
            fee_version="cn-2024-v1",
            max_participation_rate=Decimal("0.1"),
            risk_config={},
            initial_cash=Decimal("200000"),
            random_seed=42,
        )
