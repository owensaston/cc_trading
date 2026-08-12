"""Pure, decimal-only aggregation of immutable experiment results."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

EvaluationRole = Literal[
    "train", "validation", "test", "walk_forward", "cost_stress", "capacity", "regime_stress"
]
Q = Decimal("0.0000000001")
ZERO = Decimal("0")
ONE = Decimal("1")


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise ValueError("Boolean is not a decimal metric.")
    return Decimal(str(value))


def _quantize(value: Decimal) -> str:
    return str(value.quantize(Q, rounding=ROUND_HALF_UP))


def _optional_decimal(value: Any) -> str | None:
    if value is None:
        return None
    return _quantize(_decimal(value))


class EvaluationPolicy(BaseModel):
    """Versioned hard-gate policy; all thresholds are serialized as strings."""

    model_config = ConfigDict(frozen=True)

    policy_version: str = Field(min_length=1, max_length=64)
    minimum_oos_observations: int = Field(default=60, ge=1)
    required_roles: tuple[EvaluationRole, ...] = ("validation", "test")
    require_walk_forward: bool = True
    max_oos_degradation: Decimal = Field(default=Decimal("0.500000"), ge=0)
    max_cost_stress_drawdown_delta: Decimal = Field(default=Decimal("0.100000"), ge=0)
    max_parameter_sensitivity: Decimal = Field(default=Decimal("0.300000"), ge=0)
    allow_unresolved_survivorship_bias: bool = False

    @field_serializer(
        "max_oos_degradation", "max_cost_stress_drawdown_delta", "max_parameter_sensitivity"
    )
    def serialize_decimal(self, value: Decimal) -> str:
        return _quantize(value)

    @model_validator(mode="after")
    def validate_roles(self) -> EvaluationPolicy:
        if len(set(self.required_roles)) != len(self.required_roles):
            raise ValueError("required_roles must be unique")
        return self


class EvaluationRunInput(BaseModel):
    """One already-completed experiment and its verified equity series."""

    model_config = ConfigDict(frozen=True)

    experiment_id: str
    strategy_version_id: str
    role: EvaluationRole
    data_snapshot_id: str
    benchmark_instrument_id: str
    deterministic_result_hash: str
    start_date: date | None = None
    end_date: date | None = None
    dates: tuple[date, ...] = ()
    equity_values: tuple[Decimal, ...] = ()
    experiment_metrics: dict[str, Any] = Field(default_factory=dict)
    artifact_complete: bool = True

    @model_validator(mode="after")
    def validate_series(self) -> EvaluationRunInput:
        if len(self.dates) != len(self.equity_values):
            raise ValueError("dates and equity_values must have equal lengths")
        if len(set(self.dates)) != len(self.dates):
            raise ValueError("equity dates must be unique")
        if any(value <= ZERO for value in self.equity_values):
            raise ValueError("equity values must be positive")
        return self


class StrategyEvaluationResult(BaseModel):
    """Immutable evaluation payload suitable for PostgreSQL JSON and an artifact report."""

    model_config = ConfigDict(frozen=True)

    evaluation_id: str
    strategy_version_id: str
    policy_version: str
    calculator_version: str
    input_sha256: str
    input_manifest: dict[str, Any]
    metrics: dict[str, Any]
    gates: tuple[dict[str, Any], ...]
    score: Decimal | None
    score_components: dict[str, Any]
    verdict: Literal["PASS", "RESEARCH", "REJECT"]
    status: Literal["completed", "failed"] = "completed"
    artifact_relative_path: str | None = None

    @field_serializer("score")
    def serialize_score(self, value: Decimal | None) -> str | None:
        return _optional_decimal(value)


class EvaluationService:
    """Calculate metrics without touching providers, repositories, or order execution."""

    def __init__(self, *, calculator_version: str = "metric_calculator_v1") -> None:
        self.calculator_version = calculator_version

    def evaluate(
        self,
        evaluation_id: str,
        strategy_version_id: str,
        policy: EvaluationPolicy,
        runs: tuple[EvaluationRunInput, ...],
        *,
        risk_free_rate: Decimal = ZERO,
        annualization_days: int = 252,
    ) -> StrategyEvaluationResult:
        if not runs:
            raise ValueError("EVALUATION_INCOMPLETE")
        if annualization_days < 1:
            raise ValueError("annualization_days must be positive")
        if any(run.strategy_version_id != strategy_version_id for run in runs):
            raise ValueError("EVALUATION_INPUT_MISMATCH")
        if len({(run.experiment_id, run.role) for run in runs}) != len(runs):
            raise ValueError("EVALUATION_INPUT_MISMATCH")

        by_role: dict[str, dict[str, Any]] = {}
        input_runs: list[dict[str, Any]] = []
        for run in runs:
            calculated = self._run_metrics(run, risk_free_rate, annualization_days)
            by_role[run.role] = calculated
            input_runs.append(
                {
                    "experiment_id": run.experiment_id,
                    "role": run.role,
                    "data_snapshot_id": run.data_snapshot_id,
                    "benchmark_instrument_id": run.benchmark_instrument_id,
                    "deterministic_result_hash": run.deterministic_result_hash,
                    "start_date": run.start_date.isoformat() if run.start_date else None,
                    "end_date": run.end_date.isoformat() if run.end_date else None,
                    "observations": len(run.equity_values),
                    "artifact_complete": run.artifact_complete,
                }
            )

        gates = self._gates(policy, runs, by_role)
        failed = [gate for gate in gates if gate["passed"] is False]
        unknown = [gate for gate in gates if gate["passed"] is None]
        verdict: Literal["PASS", "RESEARCH", "REJECT"] = (
            "REJECT" if failed else "RESEARCH" if unknown else "PASS"
        )
        aggregate = self._aggregate(by_role, runs, risk_free_rate, annualization_days)
        correlations = self._correlations(runs)
        score, components = self._score(aggregate, by_role, correlations)
        metrics = {
            "aggregate": aggregate,
            "by_role": by_role,
            "correlation": correlations,
            "availability": {"unknown_gate_count": len(unknown)},
        }
        input_manifest = {
            "strategy_version_id": strategy_version_id,
            "policy": policy.model_dump(mode="json"),
            "calculator_version": self.calculator_version,
            "risk_free_rate": _quantize(risk_free_rate),
            "annualization_days": annualization_days,
            "runs": input_runs,
        }
        input_sha256 = hashlib.sha256(
            json.dumps(
                input_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        return StrategyEvaluationResult(
            evaluation_id=evaluation_id,
            strategy_version_id=strategy_version_id,
            policy_version=policy.policy_version,
            calculator_version=self.calculator_version,
            input_sha256=input_sha256,
            input_manifest=input_manifest,
            metrics=metrics,
            gates=tuple(gates),
            score=score,
            score_components=components,
            verdict=verdict,
        )

    def _run_metrics(
        self, run: EvaluationRunInput, risk_free_rate: Decimal, annualization_days: int
    ) -> dict[str, Any]:
        observations = len(run.equity_values)
        if observations < 2:
            return {
                "observations": observations,
                "total_return": None,
                "annualized_return": None,
                "volatility": None,
                "downside_volatility": None,
                "sharpe": None,
                "sortino": None,
                "max_drawdown": None,
                "max_drawdown_days": None,
                "current_drawdown": None,
                "turnover": _optional_metric(run, "turnover"),
                "fees": _optional_metric(run, "total_fees", "fees"),
                "slippage_cost": _optional_metric(run, "slippage_cost"),
                "rejection_rate": _optional_metric(run, "rejection_rate"),
                "parameter_sensitivity": _optional_metric(run, "parameter_sensitivity"),
                "survivorship_bias_resolved": run.experiment_metrics.get(
                    "survivorship_bias_resolved"
                ),
            }
        equities = run.equity_values
        daily_returns = tuple(
            equities[index] / equities[index - 1] - ONE for index in range(1, observations)
        )
        total_return = equities[-1] / equities[0] - ONE
        annualized_return = self._annualized_return(
            total_return, len(daily_returns), annualization_days
        )
        mean = sum(daily_returns, ZERO) / Decimal(len(daily_returns))
        variance = sum((item - mean) ** 2 for item in daily_returns) / Decimal(len(daily_returns))
        volatility = variance.sqrt() * Decimal(annualization_days).sqrt()
        daily_rf = (ONE + risk_free_rate).ln() / Decimal(annualization_days)
        downside = tuple(min(item - daily_rf, ZERO) ** 2 for item in daily_returns)
        downside_volatility = (sum(downside, ZERO) / Decimal(len(downside))).sqrt() * Decimal(
            annualization_days
        ).sqrt()
        excess = annualized_return - risk_free_rate
        sharpe = excess / volatility if volatility else None
        sortino = excess / downside_volatility if downside_volatility else None
        peak = equities[0]
        max_drawdown = ZERO
        drawdown_days = 0
        current_drawdown = ZERO
        for equity in equities:
            peak = max(peak, equity)
            drawdown = equity / peak - ONE
            if drawdown < max_drawdown:
                max_drawdown = drawdown
            current_drawdown = drawdown
            drawdown_days = drawdown_days + 1 if drawdown < ZERO else 0
        return {
            "observations": observations,
            "total_return": _quantize(total_return),
            "annualized_return": _quantize(annualized_return),
            "volatility": _quantize(volatility),
            "downside_volatility": _quantize(downside_volatility),
            "sharpe": _optional_decimal(sharpe),
            "sortino": _optional_decimal(sortino),
            "max_drawdown": _quantize(max_drawdown),
            "max_drawdown_days": drawdown_days,
            "current_drawdown": _quantize(current_drawdown),
            "turnover": _optional_metric(run, "turnover"),
            "fees": _optional_metric(run, "total_fees", "fees"),
            "slippage_cost": _optional_metric(run, "slippage_cost"),
            "rejection_rate": _optional_metric(run, "rejection_rate"),
            "parameter_sensitivity": _optional_metric(run, "parameter_sensitivity"),
            "survivorship_bias_resolved": run.experiment_metrics.get("survivorship_bias_resolved"),
        }

    @staticmethod
    def _annualized_return(
        total_return: Decimal, observations: int, annualization_days: int
    ) -> Decimal:
        if ONE + total_return <= ZERO:
            return total_return
        return (
            (ONE + total_return).ln() * Decimal(annualization_days) / Decimal(observations)
        ).exp() - ONE

    def _gates(
        self,
        policy: EvaluationPolicy,
        runs: tuple[EvaluationRunInput, ...],
        by_role: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        roles = {run.role for run in runs}
        gates: list[dict[str, Any]] = []
        for role in policy.required_roles:
            gates.append(
                {
                    "code": f"required_role:{role}",
                    "passed": role in roles,
                    "actual": role in roles,
                    "threshold": True,
                }
            )
        if policy.require_walk_forward:
            gates.append(
                {
                    "code": "walk_forward_required",
                    "passed": "walk_forward" in roles,
                    "actual": "walk_forward" in roles,
                    "threshold": True,
                }
            )
        test = by_role.get("test") or by_role.get("validation")
        observations = test.get("observations") if test else None
        gates.append(
            {
                "code": "minimum_oos_observations",
                "passed": None
                if observations is None
                else observations >= policy.minimum_oos_observations,
                "actual": observations,
                "threshold": policy.minimum_oos_observations,
            }
        )
        for run in runs:
            gates.append(
                {
                    "code": f"artifact_complete:{run.role}",
                    "passed": run.artifact_complete,
                    "actual": run.artifact_complete,
                    "threshold": True,
                }
            )
        train = by_role.get("train")
        test_return = _metric_decimal(test, "total_return") if test else None
        train_return = _metric_decimal(train, "total_return") if train else None
        degradation = None
        if train_return is not None and train_return > ZERO and test_return is not None:
            degradation = ONE - (test_return / train_return)
        gates.append(
            {
                "code": "oos_degradation",
                "passed": None
                if degradation is None
                else degradation <= policy.max_oos_degradation,
                "actual": _optional_decimal(degradation),
                "threshold": _quantize(policy.max_oos_degradation),
            }
        )
        stress = by_role.get("cost_stress")
        base = test or by_role.get("validation")
        stress_delta = None
        if (
            stress
            and base
            and stress.get("max_drawdown") is not None
            and base.get("max_drawdown") is not None
        ):
            stress_delta = abs(_metric_decimal(stress, "max_drawdown") or ZERO) - abs(
                _metric_decimal(base, "max_drawdown") or ZERO
            )
        gates.append(
            {
                "code": "cost_stress_drawdown_delta",
                "passed": None
                if stress_delta is None
                else stress_delta <= policy.max_cost_stress_drawdown_delta,
                "actual": _optional_decimal(stress_delta),
                "threshold": _quantize(policy.max_cost_stress_drawdown_delta),
            }
        )
        sensitivity = next(
            (
                _metric_decimal(item, "parameter_sensitivity")
                for item in by_role.values()
                if item.get("parameter_sensitivity") is not None
            ),
            None,
        )
        gates.append(
            {
                "code": "parameter_sensitivity",
                "passed": None
                if sensitivity is None
                else sensitivity <= policy.max_parameter_sensitivity,
                "actual": _optional_decimal(sensitivity),
                "threshold": _quantize(policy.max_parameter_sensitivity),
            }
        )
        unresolved = any(
            item.get("survivorship_bias_resolved") is False for item in by_role.values()
        )
        gates.append(
            {
                "code": "survivorship_bias",
                "passed": True if policy.allow_unresolved_survivorship_bias else not unresolved,
                "actual": not unresolved,
                "threshold": not policy.allow_unresolved_survivorship_bias,
            }
        )
        return gates

    def _aggregate(
        self,
        by_role: dict[str, dict[str, Any]],
        runs: tuple[EvaluationRunInput, ...],
        risk_free_rate: Decimal,
        annualization_days: int,
    ) -> dict[str, Any]:
        preferred = by_role.get("test") or by_role.get("validation") or by_role.get("train")
        result = dict(preferred or {})
        result["risk_free_rate"] = _quantize(risk_free_rate)
        result["annualization_days"] = annualization_days
        result["roles"] = sorted({run.role for run in runs})
        return result

    @staticmethod
    def _correlations(runs: tuple[EvaluationRunInput, ...]) -> dict[str, Any]:
        by_role = {run.role: run for run in runs}
        roles = sorted(by_role)
        matrix: dict[str, dict[str, str | None]] = {role: {} for role in roles}
        observations: dict[str, dict[str, int]] = {role: {} for role in roles}
        returns = {
            role: {
                day: by_role[role].equity_values[index] / by_role[role].equity_values[index - 1]
                - ONE
                for index, day in enumerate(by_role[role].dates)
                if index > 0
            }
            for role in roles
            if len(by_role[role].equity_values) > 1
        }
        for left in roles:
            for right in roles:
                common = sorted(set(returns.get(left, {})) & set(returns.get(right, {})))
                observations[left][right] = len(common)
                if len(common) < 2:
                    matrix[left][right] = None
                    continue
                left_values = [returns[left][day] for day in common]
                right_values = [returns[right][day] for day in common]
                left_mean = sum(left_values, ZERO) / Decimal(len(left_values))
                right_mean = sum(right_values, ZERO) / Decimal(len(right_values))
                covariance = sum(
                    (left_values[i] - left_mean) * (right_values[i] - right_mean)
                    for i in range(len(common))
                )
                left_var = sum(((value - left_mean) ** 2 for value in left_values), ZERO)
                right_var = sum(((value - right_mean) ** 2 for value in right_values), ZERO)
                denominator = (left_var * right_var).sqrt()
                matrix[left][right] = _optional_decimal(
                    covariance / denominator if denominator else None
                )
        return {"roles": roles, "matrix": matrix, "observations": observations}

    @staticmethod
    def _score(
        aggregate: dict[str, Any], by_role: dict[str, dict[str, Any]], correlations: dict[str, Any]
    ) -> tuple[Decimal | None, dict[str, Any]]:
        sharpe = _metric_decimal(aggregate, "sharpe")
        drawdown = _metric_decimal(aggregate, "max_drawdown")
        if sharpe is None or drawdown is None:
            return None, {"version": "evaluation_score_v1", "availability": "insufficient_metrics"}
        normalized_sharpe = max(ZERO, min(ONE, (sharpe + ONE) / Decimal("3")))
        drawdown_penalty = max(ZERO, min(ONE, abs(drawdown)))
        score = normalized_sharpe * Decimal("0.7") + (ONE - drawdown_penalty) * Decimal("0.3")
        return score, {
            "version": "evaluation_score_v1",
            "sharpe_component": _quantize(normalized_sharpe),
            "drawdown_component": _quantize(ONE - drawdown_penalty),
            "correlation_role_count": len(correlations["roles"]),
            "role_count": len(by_role),
        }


def _optional_metric(run: EvaluationRunInput, *names: str) -> str | None:
    for name in names:
        if name in run.experiment_metrics and run.experiment_metrics[name] is not None:
            try:
                return _optional_decimal(run.experiment_metrics[name])
            except (InvalidOperation, ValueError):
                return None
    return None


def _metric_decimal(metrics: dict[str, Any] | None, name: str) -> Decimal | None:
    if not metrics or metrics.get(name) is None:
        return None
    try:
        return _decimal(metrics[name])
    except (InvalidOperation, ValueError):
        return None
