"""Public BacktestRequest 1.1 models and native binding adapter."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from importlib import import_module
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)


class TargetPosition(BaseModel):
    model_config = ConfigDict(frozen=True)

    instrument_id: str
    weight: Decimal

    @field_serializer("weight")
    def _serialize_weight(self, value: Decimal) -> str:
        return f"{value:.10f}"


class TargetPortfolio(BaseModel):
    model_config = ConfigDict(frozen=True)

    positions: tuple[TargetPosition, ...] = ()


class StrategyContext(Protocol):
    current_date: int
    total_equity: str

    def history(self, instrument_id: str) -> list[str]: ...


class SmaTrendStrategy:
    def __init__(self, instrument_id: str, short_window: int = 20, long_window: int = 60) -> None:
        if short_window <= 0 or short_window >= long_window:
            raise ValueError("SMA windows must satisfy 0 < short < long.")
        self.instrument_id = instrument_id
        self.short_window = short_window
        self.long_window = long_window

    def __call__(self, context: StrategyContext) -> Any:
        values = [Decimal(value) for value in context.history(self.instrument_id)]
        if len(values) >= self.long_window:
            short = sum(values[-self.short_window :], Decimal()) / self.short_window
            long = sum(values[-self.long_window :], Decimal()) / self.long_window
            if short > long:
                return TargetPortfolio(
                    positions=(TargetPosition(instrument_id=self.instrument_id, weight=Decimal(1)),)
                )
        return TargetPortfolio()

    def on_after_close(self, context: StrategyContext) -> Any:
        return self(context)


class BacktestRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_schema_version: Literal["1.1"] = "1.1"
    data_snapshot_id: str
    strategy_snapshot: dict[str, Any]
    universe: tuple[str, ...] = Field(min_length=1)
    start_date: date
    end_date: date
    execution_rule_version: str = Field(min_length=1)
    fee_version: str = Field(min_length=1)
    slippage: dict[str, str] = Field(
        default_factory=lambda: {"buy": "0.0000000000", "sell": "0.0000000000"}
    )
    max_participation_rate: Decimal = Field(gt=0, le=1)
    risk_config: dict[str, Any]
    initial_cash: Decimal = Field(gt=0)
    initial_positions: dict[str, dict[str, int]] = Field(default_factory=dict)
    random_seed: int = Field(ge=0)

    @field_validator("strategy_snapshot")
    @classmethod
    def _validate_strategy_snapshot(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not all(
            isinstance(value.get(field), str) and value[field]
            for field in ("name", "version")
        ):
            raise ValueError("strategy_snapshot must contain non-empty name and version")
        return value

    @field_validator("universe")
    @classmethod
    def _validate_universe(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not instrument for instrument in value) or len(set(value)) != len(value):
            raise ValueError("universe instruments must be non-empty and unique")
        return value

    @field_validator("initial_positions")
    @classmethod
    def _validate_initial_positions(
        cls, value: dict[str, dict[str, int]]
    ) -> dict[str, dict[str, int]]:
        for instrument, position in value.items():
            if not instrument or any(
                not isinstance(position.get(field), int) or position[field] < 0
                for field in ("total", "sellable")
            ):
                raise ValueError("initial position quantities must be non-negative integers")
            acquired_today = position.get("acquired_today", 0)
            if not isinstance(acquired_today, int) or acquired_today < 0:
                raise ValueError("acquired_today must be a non-negative integer")
            if position["sellable"] > position["total"] or acquired_today > position["total"]:
                raise ValueError("initial position quantities are inconsistent")
        return value

    @field_validator("slippage")
    @classmethod
    def _validate_slippage(cls, value: dict[str, str]) -> dict[str, str]:
        if set(value) != {"buy", "sell"}:
            raise ValueError("slippage must contain exactly buy and sell")
        try:
            invalid = any(Decimal(rate) < 0 or Decimal(rate) >= 1 for rate in value.values())
        except InvalidOperation as error:
            raise ValueError("slippage rates must be decimal strings") from error
        if invalid:
            raise ValueError("slippage rates must be in [0, 1)")
        return value

    @model_validator(mode="after")
    def _validate_period(self) -> BacktestRequest:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be <= end_date")
        return self

    @field_serializer("max_participation_rate")
    def _serialize_rate(self, value: Decimal) -> str:
        return f"{value:.10f}"

    @field_serializer("initial_cash")
    def _serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class BacktestResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    experiment_id: str
    deterministic_result_hash: str
    metrics: dict[str, str]
    artifact_directory: str


class BacktestError(RuntimeError):
    def __init__(self, code: str, summary: str, retryable: bool, details: dict[str, Any]) -> None:
        super().__init__(summary)
        self.code = code
        self.retryable = retryable
        self.details = details


_NATIVE_DLL_HANDLES: list[object] = []
_NATIVE_DLL_DIRECTORIES: set[Path] = set()


def _prepare_native_dll_search_path() -> None:
    """Make native Arrow/Parquet DLLs discoverable in isolated Worker processes."""

    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    candidates: set[Path] = set()
    for entry in [*sys.path, *os.environ.get("PATH", "").split(os.pathsep)]:
        if not entry:
            continue
        try:
            directory = Path(entry)
            if directory.is_file():
                directory = directory.parent
            if any(directory.glob("_quant_core*.pyd")):
                candidates.add(directory)
        except OSError:
            continue
    for directory in candidates:
        if directory in _NATIVE_DLL_DIRECTORIES:
            continue
        handle = os.add_dll_directory(str(directory))
        _NATIVE_DLL_HANDLES.append(handle)
        _NATIVE_DLL_DIRECTORIES.add(directory)


def run(
    request: BacktestRequest,
    strategy: Callable[[StrategyContext], Any] | None = None,
    *,
    data_root: Path,
    artifact_root: Path,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> BacktestResult:
    _prepare_native_dll_search_path()
    native = import_module("quant._quant_core")

    callback = strategy
    if callback is not None and hasattr(callback, "on_after_close"):
        callback = callback.on_after_close

    def native_callback(context: StrategyContext) -> Any:
        assert callback is not None
        target = callback(context)
        if not isinstance(target, TargetPortfolio):
            return target
        converted = native.TargetPortfolio()
        positions = []
        for item in target.positions:
            position = native.TargetPosition()
            position.instrument_id = item.instrument_id
            position.weight = f"{item.weight:.10f}"
            positions.append(position)
        converted.positions = positions
        return converted

    try:
        request_json = request.model_dump_json()
        if not request.initial_positions:
            request_payload = json.loads(request_json)
            request_payload.pop("initial_positions", None)
            request_json = json.dumps(request_payload, ensure_ascii=False, separators=(",", ":"))
        arguments = (
            request_json,
            str(data_root),
            str(artifact_root),
            native_callback if callback is not None else None,
        )
        payload = (
            native.run_backtest_json(*arguments, progress)
            if progress is not None
            else native.run_backtest_json(*arguments)
        )
    except native.QuantCoreError as error:
        raise BacktestError(
            error.code, str(error), error.retryable, dict(error.details)
        ) from error
    return BacktestResult.model_validate(json.loads(payload))
