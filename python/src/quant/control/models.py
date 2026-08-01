"""Public M4 control-plane request models."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator


class StrategyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=4000)


class StrategyVersionCreate(BaseModel):
    source: str = Field(min_length=1, max_length=100_000)
    parameter_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    default_parameters: dict[str, Any] = Field(default_factory=dict)


class BacktestSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy_version_id: str
    data_snapshot_id: str
    universe: tuple[str, ...] = Field(min_length=1)
    benchmark_instrument_id: str
    start_date: date
    end_date: date
    parameters: dict[str, Any] = Field(default_factory=dict)
    initial_cash: Decimal = Field(default=Decimal("200000.0000"), gt=0)
    execution_rule_version: str = "cn-2024-v1"
    fee_version: str = "cn-2024-v1"
    slippage: dict[str, str] = Field(
        default_factory=lambda: {"buy": "0.0000000000", "sell": "0.0000000000"}
    )
    max_participation_rate: Decimal = Field(default=Decimal("0.1000000000"), gt=0, le=1)
    risk_config: dict[str, Any] = Field(default_factory=dict)
    random_seed: int = Field(default=42, ge=0)

    @model_validator(mode="after")
    def validate_dates_and_universe(self) -> BacktestSubmission:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be <= end_date")
        if len(set(self.universe)) != len(self.universe):
            raise ValueError("universe must contain unique instruments")
        return self

    @field_serializer("initial_cash")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"

    @field_serializer("max_participation_rate")
    def serialize_rate(self, value: Decimal) -> str:
        return f"{value:.10f}"
