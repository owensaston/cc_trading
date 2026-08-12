"""Deterministic fixed-weight multi-strategy target merger."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant.backtest.api import TargetPortfolio, TargetPosition
from quant.control.lifecycle import StrategyLifecycleStatus
from quant.portfolio.models import (
    RATE_QUANTUM,
    PortfolioMember,
    PortfolioVersion,
    lifecycle_eligible_for_member,
)


class PortfolioAllocationError(ValueError):
    """A fail-closed portfolio allocation error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class StrategySleeve(BaseModel):
    """One strategy's signal and lifecycle facts for a portfolio run."""

    model_config = ConfigDict(frozen=True)

    strategy_version_id: str = Field(min_length=1)
    lifecycle_status: StrategyLifecycleStatus
    signal_status: Literal["ready", "missing", "failed"] = "ready"
    target: TargetPortfolio | None = None
    reason: str = ""


class MemberAllocation(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy_version_id: str
    configured_weight: Decimal
    accepted_weight: Decimal
    sleeve_cash_weight: Decimal
    decision: Literal["accepted", "paused"]
    reason: str = ""


class PortfolioAllocationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    target: TargetPortfolio
    cash_weight: Decimal
    members: tuple[MemberAllocation, ...]

    @model_validator(mode="after")
    def validate_total(self) -> PortfolioAllocationResult:
        if self.cash_weight < 0 or self.cash_weight > 1:
            raise ValueError("cash_weight must be in [0, 1]")
        total = self.cash_weight + sum((item.weight for item in self.target.positions), Decimal())
        if total > Decimal("1.0000000001"):
            raise ValueError("allocation target exceeds 100 percent")
        return self


def _quantize_rate(value: Decimal) -> Decimal:
    return value.quantize(RATE_QUANTUM, rounding=ROUND_HALF_UP)


def _validate_target(target: TargetPortfolio) -> None:
    identifiers = [item.instrument_id for item in target.positions]
    if len(set(identifiers)) != len(identifiers):
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "Strategy target contains duplicate instruments."
        )
    total = Decimal()
    for item in target.positions:
        if not item.weight.is_finite() or item.weight < 0:
            raise PortfolioAllocationError(
                "PORTFOLIO_RUN_BLOCKED", "Strategy target contains an invalid weight."
            )
        total += item.weight
    if total > Decimal(1):
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "Strategy target weights exceed 100 percent."
        )


def _member_failure(member: PortfolioMember, reason: str) -> None:
    if member.required:
        raise PortfolioAllocationError("PORTFOLIO_RUN_BLOCKED", reason)


def allocate_fixed_weight(
    portfolio: PortfolioVersion,
    sleeves: tuple[StrategySleeve, ...],
) -> PortfolioAllocationResult:
    """Merge sleeves into one target, failing closed for required members."""

    sleeve_by_id = {sleeve.strategy_version_id: sleeve for sleeve in sleeves}
    if len(sleeve_by_id) != len(sleeves):
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "Duplicate strategy sleeves are not allowed."
        )
    configured_ids = {member.strategy_version_id for member in portfolio.members}
    unexpected_ids = set(sleeve_by_id) - configured_ids
    if unexpected_ids:
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "A sleeve is not a member of the portfolio version."
        )

    positions: dict[str, Decimal] = {}
    allocations: list[MemberAllocation] = []
    for member in sorted(portfolio.members, key=lambda item: item.strategy_version_id):
        sleeve = sleeve_by_id.get(member.strategy_version_id)
        if sleeve is None:
            _member_failure(member, "A configured strategy sleeve is missing.")
            allocations.append(MemberAllocation(
                strategy_version_id=member.strategy_version_id,
                configured_weight=member.target_weight,
                accepted_weight=Decimal(),
                sleeve_cash_weight=member.target_weight,
                decision="paused",
                reason="missing_sleeve",
            ))
            continue
        if not lifecycle_eligible_for_member(member, sleeve.lifecycle_status):
            _member_failure(
                member, "A configured strategy is not eligible for this portfolio mode."
            )
            allocations.append(MemberAllocation(
                strategy_version_id=member.strategy_version_id,
                configured_weight=member.target_weight,
                accepted_weight=Decimal(),
                sleeve_cash_weight=member.target_weight,
                decision="paused",
                reason="lifecycle_not_eligible",
            ))
            continue
        if sleeve.signal_status != "ready" or sleeve.target is None:
            _member_failure(member, "A configured strategy did not produce a usable signal.")
            allocations.append(MemberAllocation(
                strategy_version_id=member.strategy_version_id,
                configured_weight=member.target_weight,
                accepted_weight=Decimal(),
                sleeve_cash_weight=member.target_weight,
                decision="paused",
                reason=sleeve.reason or sleeve.signal_status,
            ))
            continue

        _validate_target(sleeve.target)
        sleeve_total = sum((item.weight for item in sleeve.target.positions), Decimal())
        sleeve_cash = _quantize_rate(member.target_weight * (Decimal(1) - sleeve_total))
        for position in sleeve.target.positions:
            try:
                contribution = _quantize_rate(member.target_weight * position.weight)
            except (InvalidOperation, ValueError) as error:
                raise PortfolioAllocationError(
                    "PORTFOLIO_RUN_BLOCKED",
                    "Strategy target could not be combined deterministically.",
                ) from error
            positions[position.instrument_id] = (
                positions.get(position.instrument_id, Decimal()) + contribution
            )
        allocations.append(MemberAllocation(
            strategy_version_id=member.strategy_version_id,
            configured_weight=member.target_weight,
            accepted_weight=member.target_weight,
            sleeve_cash_weight=sleeve_cash,
            decision="accepted",
        ))

    final_positions = tuple(
        TargetPosition(instrument_id=instrument_id, weight=_quantize_rate(weight))
        for instrument_id, weight in sorted(positions.items())
        if weight > 0
    )
    invested = sum((item.weight for item in final_positions), Decimal())
    cash_weight = _quantize_rate(Decimal(1) - invested)
    if cash_weight < portfolio.allocator.cash_reserve_weight:
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "Combined target violates the cash reserve."
        )
    if cash_weight < portfolio.risk_config.min_cash_weight:
        raise PortfolioAllocationError(
            "PORTFOLIO_RUN_BLOCKED", "Combined target violates minimum cash weight."
        )
    return PortfolioAllocationResult(
        target=TargetPortfolio(positions=final_positions),
        cash_weight=cash_weight,
        members=tuple(allocations),
    )
