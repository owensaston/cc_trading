from datetime import UTC, datetime

import pytest

from quant.control.lifecycle import (
    EvaluationVerdict,
    LifecycleActorType,
    LifecycleTransitionCommand,
    LifecycleTransitionError,
    LifecycleTransitionEvidence,
    StrategyLifecycle,
    StrategyLifecycleStatus,
    transition_lifecycle,
)


def command(
    to_status: StrategyLifecycleStatus, revision: int, **kwargs: object
) -> LifecycleTransitionCommand:
    return LifecycleTransitionCommand(
        to_status=to_status,
        expected_state_revision=revision,
        actor_type=LifecycleActorType.USER,
        actor_id="user-1",
        reason="M6 test transition",
        **kwargs,
    )


def test_lifecycle_requires_evaluation_and_approval_gates() -> None:
    state = StrategyLifecycle(strategy_version_id="version-1")
    state, event = transition_lifecycle(
        state,
        command(StrategyLifecycleStatus.BACKTEST, 0),
        event_id="event-1",
    )
    assert state.status == StrategyLifecycleStatus.BACKTEST
    assert event.state_revision == 1

    with pytest.raises(LifecycleTransitionError, match="passing evaluation") as error:
        transition_lifecycle(
            state,
            command(StrategyLifecycleStatus.VALIDATED, 1, evaluation_id="evaluation-1"),
            evidence=LifecycleTransitionEvidence(
                evaluation_complete=True,
                evaluation_verdict=EvaluationVerdict.PASS,
                data_quality_passed=True,
                artifacts_complete=False,
            ),
            event_id="event-2",
        )
    assert error.value.code == "LIFECYCLE_GATE_FAILED"

    state, _ = transition_lifecycle(
        state,
        command(StrategyLifecycleStatus.VALIDATED, 1, evaluation_id="evaluation-1"),
        evidence=LifecycleTransitionEvidence(
            evaluation_complete=True,
            evaluation_verdict=EvaluationVerdict.PASS,
            data_quality_passed=True,
            artifacts_complete=True,
        ),
        event_id="event-3",
    )
    state, _ = transition_lifecycle(
        state,
        command(
            StrategyLifecycleStatus.SHADOW,
            2,
            evaluation_id="evaluation-1",
            portfolio_version_id="portfolio-version-1",
        ),
        evidence=LifecycleTransitionEvidence(approval_present=True),
        event_id="event-4",
    )
    assert state.status == StrategyLifecycleStatus.SHADOW


def test_lifecycle_rejects_stale_revision_and_illegal_live_transition() -> None:
    state = StrategyLifecycle(strategy_version_id="version-1")
    with pytest.raises(LifecycleTransitionError) as stale:
        transition_lifecycle(
            state,
            command(StrategyLifecycleStatus.BACKTEST, 1),
            event_id="event-1",
        )
    assert stale.value.code == "LIFECYCLE_REVISION_CONFLICT"

    with pytest.raises(LifecycleTransitionError) as illegal:
        transition_lifecycle(
            state,
            command(StrategyLifecycleStatus.LIVE, 0),
            event_id="event-2",
        )
    assert illegal.value.code == "LIFECYCLE_TRANSITION_NOT_ALLOWED"


def test_lifecycle_paper_degradation_requires_trigger() -> None:
    state = StrategyLifecycle(strategy_version_id="version-1", status=StrategyLifecycleStatus.PAPER)
    when = datetime(2026, 8, 12, tzinfo=UTC)
    with pytest.raises(LifecycleTransitionError):
        transition_lifecycle(
            state,
            command(StrategyLifecycleStatus.DEGRADED, 0),
            evidence=LifecycleTransitionEvidence(),
            event_id="event-1",
        )
    next_state, event = transition_lifecycle(
        state,
        command(StrategyLifecycleStatus.DEGRADED, 0),
        evidence=LifecycleTransitionEvidence(degradation_triggered=True),
        event_id="event-2",
        occurred_at_utc=when,
    )
    assert next_state.status == StrategyLifecycleStatus.DEGRADED
    assert event.occurred_at_utc == when
