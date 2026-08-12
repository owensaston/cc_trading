import os

import pytest
from sqlalchemy import create_engine, inspect, text

from quant.data.metadata import normalize_database_url

DATABASE_URL = os.environ.get("QUANT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="Explicit PostgreSQL integration URL required."
)


def test_m6_migration_has_control_plane_tables_and_head_revision() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(normalize_database_url(DATABASE_URL))
    tables = set(inspect(engine).get_table_names())
    assert {
        "app_users", "user_sessions", "strategies", "strategy_versions", "tasks",
        "task_events", "experiments", "experiment_artifacts", "worker_heartbeats",
        "experiment_replays", "experiment_archive_attempts",
        "strategy_lifecycle_current", "strategy_lifecycle_events", "portfolios",
        "portfolio_versions", "portfolio_members",
        "strategy_evaluations", "strategy_evaluation_runs",
    } <= tables
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        triggers = set(connection.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND "
            "tgname IN ('strategy_versions_immutable','experiments_immutable',"
            "'strategy_evaluations_immutable','strategy_evaluation_runs_immutable')"
        )).scalars())
        columns = {row[0] for row in connection.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name='experiments'"
        ))}
        evaluation_columns = {row[0] for row in connection.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='strategy_evaluations'"
        ))}
        strategy_version_columns = {row[0] for row in connection.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='strategy_versions'"
        ))}
    assert revision == "20260812_0008"
    assert triggers == {
        "strategy_versions_immutable", "experiments_immutable",
        "strategy_evaluations_immutable", "strategy_evaluation_runs_immutable",
    }
    assert {
        "producer_git_sha", "producer_code_hash", "environment_lock_sha256", "engine_version",
    } <= columns
    assert {
        "parent_strategy_version_id", "lineage_kind", "lineage_metadata",
    } <= strategy_version_columns
    assert {
        "evaluation_id", "strategy_version_id", "input_sha256", "metrics", "gates", "verdict",
    } <= evaluation_columns
    task_foreign_keys = {item["name"] for item in inspect(engine).get_foreign_keys("tasks")}
    assert "fk_tasks_experiment" in task_foreign_keys
