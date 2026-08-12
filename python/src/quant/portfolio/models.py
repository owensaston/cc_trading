"""Immutable M6 portfolio configuration models."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant.control.lifecycle import StrategyLifecycleStatus

RATE_QUANTUM = Decimal("0.0000000001")


class AllocatorKind(StrEnum):
    FIXED_WEIGHT_V1 = "fixed_weight_v1"


class PortfolioVersionMode(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    RETIRED = "retired"


def _finite_nonnegative(value: Decimal, field_name: str) -> Decimal:
    if not value.is_finite() or value < 0:
        raise ValueError(f"{field_name} must be a finite non-negative decimal")
    return value


class PortfolioAllocatorConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: AllocatorKind = AllocatorKind.FIXED_WEIGHT_V1
    cash_reserve_weight: Decimal = Field(default=Decimal("0.0000000000"), ge=0, le=1)
    redistribute_paused_members: bool = False

    @model_validator(mode="after")
    def validate_values(self) -> PortfolioAllocatorConfig:
        _finite_nonnegative(self.cash_reserve_weight, "cash_reserve_weight")
        return self


class PortfolioRiskConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_single_instrument_weight: Decimal = Field(default=Decimal("1.0000000000"), ge=0, le=1)
    max_industry_weight: Decimal = Field(default=Decimal("1.0000000000"), ge=0, le=1)
    max_turnover: Decimal = Field(default=Decimal("1.0000000000"), ge=0)
    min_cash_weight: Decimal = Field(default=Decimal("0.0000000000"), ge=0, le=1)
    max_participation_rate: Decimal = Field(default=Decimal("0.1000000000"), gt=0, le=1)
    on_member_failure: Literal["fail_closed"] = "fail_closed"

    @model_validator(mode="after")
    def validate_values(self) -> PortfolioRiskConfig:
        for field_name in (
            "max_single_instrument_weight",
            "max_industry_weight",
            "max_turnover",
            "min_cash_weight",
            "max_participation_rate",
        ):
            _finite_nonnegative(getattr(self, field_name), field_name)
        return self


class PortfolioMember(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy_version_id: str = Field(min_length=1)
    mode: Literal["shadow", "paper"]
    target_weight: Decimal = Field(ge=0, le=1)
    min_weight: Decimal = Field(default=Decimal("0.0000000000"), ge=0, le=1)
    max_weight: Decimal = Field(default=Decimal("1.0000000000"), ge=0, le=1)
    required: bool = False
    source_experiment_id: str | None = None
    data_snapshot_id: str | None = None
    target_artifact_sha256: str | None = None

    @model_validator(mode="after")
    def validate_values(self) -> PortfolioMember:
        for field_name in ("target_weight", "min_weight", "max_weight"):
            _finite_nonnegative(getattr(self, field_name), field_name)
        if self.min_weight > self.max_weight:
            raise ValueError("min_weight must be <= max_weight")
        if not self.min_weight <= self.target_weight <= self.max_weight:
            raise ValueError("target_weight must be between min_weight and max_weight")
        provenance = (
            self.source_experiment_id,
            self.data_snapshot_id,
            self.target_artifact_sha256,
        )
        if self.mode == "paper" and any(not value for value in provenance):
            raise ValueError(
                "paper portfolio members must bind source_experiment_id, data_snapshot_id, "
                "and target_artifact_sha256"
            )
        return self


class PortfolioVersion(BaseModel):
    """A complete immutable configuration for one multi-strategy portfolio."""

    model_config = ConfigDict(frozen=True)

    portfolio_version_id: str = Field(min_length=1)
    portfolio_id: str = Field(min_length=1)
    version_number: int = Field(ge=1)
    mode: PortfolioVersionMode = PortfolioVersionMode.DRAFT
    allocator: PortfolioAllocatorConfig = Field(default_factory=PortfolioAllocatorConfig)
    members: tuple[PortfolioMember, ...] = Field(min_length=1)
    risk_config: PortfolioRiskConfig = Field(default_factory=PortfolioRiskConfig)
    execution_rule_version: str = Field(min_length=1)
    fee_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_values(self) -> PortfolioVersion:
        member_ids = [member.strategy_version_id for member in self.members]
        if len(set(member_ids)) != len(member_ids):
            raise ValueError("portfolio members must contain unique strategy versions")
        target_total = sum((member.target_weight for member in self.members), Decimal())
        if self.allocator.cash_reserve_weight + target_total > Decimal(1):
            raise ValueError("cash reserve and member target weights must not exceed 1")
        if self.risk_config.min_cash_weight > Decimal(1) - target_total:
            raise ValueError("minimum cash weight cannot be funded by the configured targets")
        return self


def _canonical_json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, BaseModel):
        return _canonical_json_value(value.model_dump())
    if isinstance(value, dict):
        return {str(key): _canonical_json_value(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical_json_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    return value


def portfolio_version_config_hash(version: PortfolioVersion) -> str:
    """Hash only immutable configuration, using stable decimal strings."""

    payload = _canonical_json_value({
        "mode": version.mode,
        "allocator": version.allocator,
        "members": version.members,
        "risk_config": version.risk_config,
        "execution_rule_version": version.execution_rule_version,
        "fee_version": version.fee_version,
    })
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def lifecycle_eligible_for_member(
    member: PortfolioMember, status: StrategyLifecycleStatus
) -> bool:
    if member.mode == "paper":
        return status == StrategyLifecycleStatus.PAPER
    return status in {
        StrategyLifecycleStatus.VALIDATED,
        StrategyLifecycleStatus.SHADOW,
        StrategyLifecycleStatus.PAPER,
    }
