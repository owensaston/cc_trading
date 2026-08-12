"""Public M4 control-plane request models."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from quant.control.lifecycle import StrategyLifecycleStatus
from quant.evaluation.service import EvaluationPolicy, EvaluationRole
from quant.portfolio.models import (
    PortfolioAllocatorConfig,
    PortfolioMember,
    PortfolioRiskConfig,
    PortfolioVersion,
    PortfolioVersionMode,
)


class StrategyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=4000)


class StrategyVersionCreate(BaseModel):
    source: str = Field(min_length=1, max_length=100_000)
    parameter_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    default_parameters: dict[str, Any] = Field(default_factory=dict)
    parent_strategy_version_id: str | None = None
    lineage_kind: Literal["manual", "mutation", "fork", "import"] = "manual"
    lineage_metadata: dict[str, Any] = Field(default_factory=dict)


class LifecycleTransitionRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    to_status: StrategyLifecycleStatus
    expected_state_revision: int = Field(ge=0)
    evaluation_id: str | None = None
    portfolio_version_id: str | None = None
    reason: str = Field(min_length=1, max_length=4000)


class PortfolioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=4000)


class PortfolioVersionCreate(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: PortfolioVersionMode = PortfolioVersionMode.DRAFT
    allocator: PortfolioAllocatorConfig = Field(default_factory=PortfolioAllocatorConfig)
    members: tuple[PortfolioMember, ...] = Field(min_length=1)
    risk_config: PortfolioRiskConfig = Field(default_factory=PortfolioRiskConfig)
    execution_rule_version: str = Field(min_length=1, max_length=64)
    fee_version: str = Field(min_length=1, max_length=64)

    def to_domain(
        self, portfolio_id: str, portfolio_version_id: str, version_number: int
    ) -> PortfolioVersion:
        return PortfolioVersion(
            portfolio_version_id=portfolio_version_id,
            portfolio_id=portfolio_id,
            version_number=version_number,
            mode=self.mode,
            allocator=self.allocator,
            members=self.members,
            risk_config=self.risk_config,
            execution_rule_version=self.execution_rule_version,
            fee_version=self.fee_version,
        )


class PortfolioRunSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    portfolio_version_id: str = Field(min_length=1)
    data_snapshot_id: str = Field(min_length=1)
    mode: Literal["shadow", "paper"]
    start_date: date
    end_date: date
    random_seed: int = Field(default=42, ge=0)

    @model_validator(mode="after")
    def validate_dates(self) -> PortfolioRunSubmission:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be <= end_date")
        return self


class PaperScheduleUpdate(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool
    run_time: str = Field(default="16:30", pattern=r"^\d{2}:\d{2}$")
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=64)


class PaperReconciliationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    trade_date: date


class DataSnapshotQualityApproval(BaseModel):
    model_config = ConfigDict(frozen=True)

    reconciliation_id: str = Field(min_length=1)


class DataReconciliationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    dataset: str = Field(min_length=1, max_length=64)
    primary_version_id: str = Field(min_length=1)
    secondary_version_id: str = Field(min_length=1)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_window(self) -> DataReconciliationRequest:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be <= end_date")
        if self.primary_version_id == self.secondary_version_id:
            raise ValueError("primary and secondary versions must differ")
        return self


class EvaluationRunRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    experiment_id: str
    role: EvaluationRole


class EvaluationSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    policy_version: str = Field(min_length=1, max_length=64)
    runs: tuple[EvaluationRunRequest, ...] = Field(min_length=1, max_length=32)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_runs(self) -> EvaluationSubmission:
        if len({(item.experiment_id, item.role) for item in self.runs}) != len(self.runs):
            raise ValueError("evaluation runs must be unique by experiment and role")
        if self.parameters.get("annualization_days", 252) < 1:
            raise ValueError("annualization_days must be positive")
        return self

    def to_policy(self) -> EvaluationPolicy:
        return EvaluationPolicy(policy_version=self.policy_version)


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
