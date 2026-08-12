from decimal import Decimal

import pytest

from quant.backtest.api import TargetPortfolio, TargetPosition
from quant.control.lifecycle import StrategyLifecycleStatus
from quant.portfolio import (
    PortfolioAllocationError,
    PortfolioMember,
    PortfolioRiskConfig,
    PortfolioVersion,
    StrategySleeve,
    allocate_fixed_weight,
    portfolio_version_config_hash,
)


def portfolio(*members: PortfolioMember, cash_reserve: str = "0.2000000000") -> PortfolioVersion:
    from quant.portfolio.models import PortfolioAllocatorConfig

    return PortfolioVersion(
        portfolio_version_id="portfolio-version-1",
        portfolio_id="portfolio-1",
        version_number=1,
        allocator=PortfolioAllocatorConfig(cash_reserve_weight=Decimal(cash_reserve)),
        members=members,
        risk_config=PortfolioRiskConfig(min_cash_weight=Decimal(cash_reserve)),
        execution_rule_version="cn-2024-v1",
        fee_version="cn-2024-v1",
    )


def member(
    version: str, weight: str, mode: str = "shadow", required: bool = False
) -> PortfolioMember:
    return PortfolioMember(
        strategy_version_id=version,
        mode=mode,  # type: ignore[arg-type]
        target_weight=Decimal(weight),
        max_weight=Decimal(weight),
        required=required,
    )


def test_fixed_weight_allocator_merges_overlapping_positions_and_preserves_cash() -> None:
    config = portfolio(member("s-a", "0.4000000000"), member("s-b", "0.4000000000"))
    result = allocate_fixed_weight(
        config,
        (
            StrategySleeve(
                strategy_version_id="s-b",
                lifecycle_status=StrategyLifecycleStatus.SHADOW,
                target=TargetPortfolio(positions=(TargetPosition(
                    instrument_id="600000.SSE", weight=Decimal("0.5000000000")
                ),)),
            ),
            StrategySleeve(
                strategy_version_id="s-a",
                lifecycle_status=StrategyLifecycleStatus.VALIDATED,
                target=TargetPortfolio(positions=(TargetPosition(
                    instrument_id="600000.SSE", weight=Decimal("0.2500000000")
                ),)),
            ),
        ),
    )
    assert result.target.positions[0].weight == Decimal("0.3000000000")
    assert result.cash_weight == Decimal("0.7000000000")
    assert [item.strategy_version_id for item in result.members] == ["s-a", "s-b"]


def test_optional_failed_member_becomes_cash_but_required_member_blocks() -> None:
    optional = portfolio(member("s-a", "0.4000000000"))
    optional_result = allocate_fixed_weight(
        optional,
        (StrategySleeve(
            strategy_version_id="s-a",
            lifecycle_status=StrategyLifecycleStatus.SHADOW,
            signal_status="failed",
            reason="signal timeout",
        ),),
    )
    assert optional_result.target.positions == ()
    assert optional_result.cash_weight == Decimal("1.0000000000")
    assert optional_result.members[0].reason == "signal timeout"

    required = portfolio(member("s-a", "0.4000000000", required=True))
    with pytest.raises(PortfolioAllocationError) as error:
        allocate_fixed_weight(
            required,
            (StrategySleeve(
                strategy_version_id="s-a",
                lifecycle_status=StrategyLifecycleStatus.SHADOW,
                signal_status="missing",
            ),),
        )
    assert error.value.code == "PORTFOLIO_RUN_BLOCKED"


def test_portfolio_config_rejects_invalid_weights_and_hash_is_stable() -> None:
    with pytest.raises(ValueError, match="must not exceed 1"):
        portfolio(member("s-a", "0.9000000000"), member("s-b", "0.2000000000"), cash_reserve="0")
    config = portfolio(member("s-a", "0.4000000000"), member("s-b", "0.4000000000"))
    assert portfolio_version_config_hash(config) == portfolio_version_config_hash(config)
    changed_id = config.model_copy(update={"portfolio_version_id": "portfolio-version-2"})
    assert portfolio_version_config_hash(config) == portfolio_version_config_hash(changed_id)
