"""Typed Python facade for the native deterministic backtest engine."""

from quant.backtest.api import (
    BacktestError,
    BacktestRequest,
    BacktestResult,
    SmaTrendStrategy,
    TargetPortfolio,
    TargetPosition,
    run,
)

__all__ = [
    "BacktestError",
    "BacktestRequest",
    "BacktestResult",
    "SmaTrendStrategy",
    "TargetPortfolio",
    "TargetPosition",
    "run",
]
