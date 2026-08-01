"""Compilation and execution adapter for controlled Python strategies."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from quant.backtest.api import StrategyContext, TargetPortfolio, TargetPosition
from quant.control.security import SAFE_BUILTINS, StrategyValidationError, validate_strategy_source


def compile_strategy(
    source: str, parameters: dict[str, Any],
    log_callback: Callable[[str], None] | None = None,
) -> Callable[[StrategyContext], TargetPortfolio]:
    issues = validate_strategy_source(source)
    if issues:
        raise StrategyValidationError(issues)
    builtins = dict(SAFE_BUILTINS)
    builtins["print"] = lambda *values, **_: (
        log_callback(" ".join(str(value) for value in values)) if log_callback else None
    )
    namespace: dict[str, Any] = {
        "__builtins__": builtins,
        "Decimal": Decimal,
        "TargetPortfolio": TargetPortfolio,
        "TargetPosition": TargetPosition,
    }
    exec(compile(source, "<controlled-strategy>", "exec"), namespace, namespace)
    entrypoint = namespace["on_after_close"]

    def callback(context: StrategyContext) -> TargetPortfolio:
        result = entrypoint(context, parameters)
        if not isinstance(result, TargetPortfolio):
            raise TypeError("on_after_close must return TargetPortfolio.")
        return result

    return callback
