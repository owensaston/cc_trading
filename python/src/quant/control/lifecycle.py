"""M6 strategy-version lifecycle state machine.

The lifecycle is deliberately independent from persistence.  The repository
layer stores the current projection and append-only events; this module owns
the legal transitions and their gates.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class StrategyLifecycleStatus(StrEnum):
    IDEA = "IDEA"
    RESEARCH = "RESEARCH"
    BACKTEST = "BACKTEST"
    VALIDATED = "VALIDATED"
    SHADOW = "SHADOW"
    PAPER = "PAPER"
    LIVE = "LIVE"
    DEGRADED = "DEGRADED"
    REJECTED = "REJECTED"
    RETIRED = "RETIRED"


class LifecycleActorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    WORKER = "worker"


class EvaluationVerdict(StrEnum):
    PASS = "PASS"
    RESEARCH = "RESEARCH"
    REJECT = "REJECT"


class LifecycleTransitionError(ValueError):
    """A rejected lifecycle transition with a stable API-facing error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class StrategyLifecycle(BaseModel):
    """The current, query-optimized lifecycle projection for one version."""

    model_config = ConfigDict(frozen=True)

    strategy_version_id: str = Field(min_length=1)
    status: StrategyLifecycleStatus = StrategyLifecycleStatus.RESEARCH
    state_revision: int = Field(default=0, ge=0)
    latest_evaluation_id: str | None = None
    reason: str = ""
    updated_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LifecycleTransitionCommand(BaseModel):
    """User/system intent to move a version to another lifecycle state."""

    model_config = ConfigDict(frozen=True)

    to_status: StrategyLifecycleStatus
    expected_state_revision: int = Field(ge=0)
    actor_type: LifecycleActorType
    actor_id: str = Field(min_length=1)
    evaluation_id: str | None = None
    portfolio_version_id: str | None = None
    reason: str = Field(min_length=1, max_length=4000)


class LifecycleTransitionEvidence(BaseModel):
    """Facts supplied by evaluation/运行 services to satisfy a transition gate."""

    model_config = ConfigDict(frozen=True)

    evaluation_complete: bool = False
    evaluation_verdict: EvaluationVerdict | None = None
    data_quality_passed: bool = False
    artifacts_complete: bool = False
    approval_present: bool = False
    shadow_observations: int = Field(default=0, ge=0)
    minimum_shadow_observations: int = Field(default=0, ge=0)
    runtime_healthy: bool = False
    account_reconciled: bool = False
    degradation_triggered: bool = False


class LifecycleEvent(BaseModel):
    """Append-only audit event emitted by a successful transition."""

    model_config = ConfigDict(frozen=True)

    strategy_version_id: str
    event_id: str = Field(min_length=1)
    from_status: StrategyLifecycleStatus
    to_status: StrategyLifecycleStatus
    state_revision: int = Field(ge=1)
    actor_type: LifecycleActorType
    actor_id: str
    evaluation_id: str | None = None
    portfolio_version_id: str | None = None
    reason: str
    occurred_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))


_ALLOWED_TRANSITIONS: dict[StrategyLifecycleStatus, frozenset[StrategyLifecycleStatus]] = {
    StrategyLifecycleStatus.IDEA: frozenset({StrategyLifecycleStatus.RESEARCH}),
    StrategyLifecycleStatus.RESEARCH: frozenset({
        StrategyLifecycleStatus.BACKTEST,
        StrategyLifecycleStatus.RETIRED,
    }),
    StrategyLifecycleStatus.BACKTEST: frozenset({
        StrategyLifecycleStatus.RESEARCH,
        StrategyLifecycleStatus.VALIDATED,
        StrategyLifecycleStatus.REJECTED,
    }),
    StrategyLifecycleStatus.VALIDATED: frozenset({
        StrategyLifecycleStatus.RESEARCH,
        StrategyLifecycleStatus.SHADOW,
    }),
    StrategyLifecycleStatus.SHADOW: frozenset({
        StrategyLifecycleStatus.PAPER,
        StrategyLifecycleStatus.DEGRADED,
        StrategyLifecycleStatus.RETIRED,
    }),
    StrategyLifecycleStatus.PAPER: frozenset({
        StrategyLifecycleStatus.DEGRADED,
        StrategyLifecycleStatus.RETIRED,
    }),
    StrategyLifecycleStatus.LIVE: frozenset(),
    StrategyLifecycleStatus.DEGRADED: frozenset({
        StrategyLifecycleStatus.SHADOW,
        StrategyLifecycleStatus.RESEARCH,
        StrategyLifecycleStatus.RETIRED,
    }),
    StrategyLifecycleStatus.REJECTED: frozenset({StrategyLifecycleStatus.RETIRED}),
    StrategyLifecycleStatus.RETIRED: frozenset(),
}


def allowed_lifecycle_transitions(
    status: StrategyLifecycleStatus,
) -> frozenset[StrategyLifecycleStatus]:
    """Return a copy-like immutable view of legal next states."""

    return _ALLOWED_TRANSITIONS[status]


def _require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise LifecycleTransitionError(code, message)


def _check_gate(
    current: StrategyLifecycle,
    command: LifecycleTransitionCommand,
    evidence: LifecycleTransitionEvidence,
) -> None:
    target = command.to_status
    if (
        current.status == StrategyLifecycleStatus.BACKTEST
        and target == StrategyLifecycleStatus.VALIDATED
    ):
        _require(
            evidence.evaluation_complete
            and evidence.evaluation_verdict == EvaluationVerdict.PASS
            and evidence.data_quality_passed
            and evidence.artifacts_complete,
            "LIFECYCLE_GATE_FAILED",
            "A complete passing evaluation, clean data quality and complete artifacts "
            "are required.",
        )
    elif (
        current.status == StrategyLifecycleStatus.BACKTEST
        and target == StrategyLifecycleStatus.REJECTED
    ):
        _require(
            evidence.evaluation_complete
            and evidence.evaluation_verdict == EvaluationVerdict.REJECT,
            "LIFECYCLE_GATE_FAILED",
            "A completed rejected evaluation is required.",
        )
    elif (
        current.status == StrategyLifecycleStatus.VALIDATED
        and target == StrategyLifecycleStatus.SHADOW
    ):
        _require(
            evidence.approval_present and command.portfolio_version_id is not None,
            "LIFECYCLE_GATE_FAILED",
            "Shadow admission requires approval and a portfolio version.",
        )
    elif (
        current.status == StrategyLifecycleStatus.SHADOW
        and target == StrategyLifecycleStatus.PAPER
    ):
        _require(
            evidence.approval_present
            and evidence.runtime_healthy
            and evidence.account_reconciled
            and evidence.shadow_observations >= evidence.minimum_shadow_observations,
            "LIFECYCLE_GATE_FAILED",
            "Paper admission requires approval, healthy shadow runs and a reconciled account.",
        )
    elif (
        current.status == StrategyLifecycleStatus.PAPER
        and target == StrategyLifecycleStatus.DEGRADED
    ):
        _require(
            evidence.degradation_triggered,
            "LIFECYCLE_GATE_FAILED",
            "Paper degradation requires a recorded degradation trigger.",
        )
    elif (
        current.status == StrategyLifecycleStatus.DEGRADED
        and target == StrategyLifecycleStatus.SHADOW
    ):
        _require(
            evidence.approval_present and evidence.runtime_healthy,
            "LIFECYCLE_GATE_FAILED",
            "Recovery to shadow requires approval and a healthy runtime.",
        )


def transition_lifecycle(
    current: StrategyLifecycle,
    command: LifecycleTransitionCommand,
    *,
    evidence: LifecycleTransitionEvidence | None = None,
    event_id: str,
    occurred_at_utc: datetime | None = None,
) -> tuple[StrategyLifecycle, LifecycleEvent]:
    """Apply one legal, gated transition and return the new projection/event."""

    if current.state_revision != command.expected_state_revision:
        raise LifecycleTransitionError(
            "LIFECYCLE_REVISION_CONFLICT",
            "The lifecycle changed after the transition command was read.",
        )
    if command.to_status not in _ALLOWED_TRANSITIONS[current.status]:
        raise LifecycleTransitionError(
            "LIFECYCLE_TRANSITION_NOT_ALLOWED",
            f"{current.status} cannot transition to {command.to_status}.",
        )
    checked_evidence = evidence or LifecycleTransitionEvidence()
    _check_gate(current, command, checked_evidence)
    timestamp = occurred_at_utc or datetime.now(UTC)
    next_state = current.model_copy(
        update={
            "status": command.to_status,
            "state_revision": current.state_revision + 1,
            "latest_evaluation_id": command.evaluation_id or current.latest_evaluation_id,
            "reason": command.reason,
            "updated_at_utc": timestamp,
        }
    )
    event = LifecycleEvent(
        event_id=event_id,
        strategy_version_id=current.strategy_version_id,
        from_status=current.status,
        to_status=command.to_status,
        state_revision=next_state.state_revision,
        actor_type=command.actor_type,
        actor_id=command.actor_id,
        evaluation_id=command.evaluation_id,
        portfolio_version_id=command.portfolio_version_id,
        reason=command.reason,
        occurred_at_utc=timestamp,
    )
    return next_state, event
