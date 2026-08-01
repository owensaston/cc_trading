import os

import pytest
from sqlalchemy import create_engine, inspect, text

from quant.data.metadata import normalize_database_url

DATABASE_URL = os.environ.get("QUANT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL, reason="Explicit PostgreSQL integration URL required."
)


def test_m4_migration_has_control_plane_tables_and_head_revision() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(normalize_database_url(DATABASE_URL))
    tables = set(inspect(engine).get_table_names())
    assert {
        "app_users", "user_sessions", "strategies", "strategy_versions", "tasks",
        "task_events", "experiments", "experiment_artifacts", "worker_heartbeats",
    } <= tables
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        triggers = set(connection.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND "
            "tgname IN ('strategy_versions_immutable','experiments_immutable')"
        )).scalars())
    assert revision == "20260803_0004"
    assert triggers == {"strategy_versions_immutable", "experiments_immutable"}
    task_foreign_keys = {item["name"] for item in inspect(engine).get_foreign_keys("tasks")}
    assert "fk_tasks_experiment" in task_foreign_keys
