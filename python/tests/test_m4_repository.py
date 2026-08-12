import pytest

from quant.control.repository import InMemoryControlRepository


def test_task_idempotency_and_state_machine() -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    payload = {"strategy_version_id": "version-1", "value": "1.0000"}
    first, created = repository.submit_task(owner, "backtest", "request-123", payload)
    repeated, repeated_created = repository.submit_task(owner, "backtest", "request-123", payload)

    assert created is True
    assert repeated_created is False
    assert first["task_id"] == repeated["task_id"]
    claimed = repository.claim_task("worker-1", 30)
    assert claimed is not None
    assert claimed["status"] == "claimed"
    assert claimed["attempts"] == 1
    assert repository.heartbeat_task(first["task_id"], "worker-1", 30) is True
    repository.requeue_task(first["task_id"], {
        "code": "DEPENDENCY_UNAVAILABLE", "retryable": True,
    })
    assert repository.get_task(owner, first["task_id"])["status"] == "queued"  # type: ignore[index]
    assert [event["event_type"] for event in repository.list_events(first["task_id"], 0)] == [
        "task.queued", "task.claimed", "task.retrying"
    ]


def test_queued_task_cancels_terminally() -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    task, _ = repository.submit_task(owner, "backtest", "request-123", {"value": 1})
    cancelled = repository.cancel_task(owner, task["task_id"])
    assert cancelled is not None
    assert cancelled["status"] == "cancelled"


def test_worker_heartbeat_reports_a_fresh_worker() -> None:
    repository = InMemoryControlRepository()
    assert repository.worker_health(30) is None
    repository.record_worker_heartbeat("worker-1", "0.1.0", {"concurrency": 1})
    health = repository.worker_health(30)
    assert health is not None and health["worker_id"] == "worker-1"


def test_strategy_versions_and_experiment_are_owner_scoped() -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    updated = repository.update_strategy(owner, strategy["strategy_id"], "updated", False)
    assert updated is not None and updated["description"] == "updated"
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "a" * 64, {"type": "object"}, {}
    )
    duplicate = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "a" * 64, {"type": "object"}, {}
    )
    assert duplicate["strategy_version_id"] == version["strategy_version_id"]
    task, _ = repository.submit_task(owner, "backtest", "request-123", {"value": 1})
    experiment = repository.save_experiment(
        task["task_id"], version["strategy_version_id"], "snapshot", "benchmark",
        {"experiment_id": "exp-123", "deterministic_result_hash": "b" * 64, "metrics": {}},
        "experiments/exp-123", {}, [],
    )
    assert repository.get_experiment(owner, experiment["experiment_id"]) == experiment
    items, total = repository.list_experiments(owner)
    assert items == [experiment]
    assert total == 1
    paginated, _ = repository.list_experiments(owner, limit=1, offset=1)
    assert paginated == []


def test_strategy_version_lineage_requires_same_strategy_parent() -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    first = repository.create_strategy(owner, "First", "")
    second = repository.create_strategy(owner, "Second", "")
    parent = repository.create_strategy_version(
        owner, first["strategy_id"], "source-1", "1" * 64, {"type": "object"}, {}
    )
    with pytest.raises(ValueError, match="PARENT_MISMATCH"):
        repository.create_strategy_version(
            owner, second["strategy_id"], "source-2", "2" * 64, {"type": "object"}, {},
            parent["strategy_version_id"],
        )


def test_session_lifecycle() -> None:
    from datetime import UTC, datetime, timedelta

    from quant.control.security import issue_session_secrets

    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    values = issue_session_secrets()
    repository.create_session(owner, values.token_hash, values.csrf_token,
                              datetime.now(UTC) + timedelta(hours=1))
    assert repository.session_by_token(values.token) is not None
    repository.delete_session(values.token)
    assert repository.session_by_token(values.token) is None
