"""Add the M4 authenticated research control plane."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260803_0003"
down_revision: str | None = "20260802_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_users",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute("CREATE UNIQUE INDEX uq_single_app_user ON app_users ((true))")
    op.create_table(
        "user_sessions",
        sa.Column("session_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("app_users.user_id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("csrf_token", sa.String(128), nullable=False),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "strategies",
        sa.Column("strategy_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("app_users.user_id"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("current_version_id", sa.String(36)),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", "name", name="uq_strategy_owner_name"),
    )
    op.create_table(
        "strategy_versions",
        sa.Column("strategy_version_id", sa.String(36), primary_key=True),
        sa.Column("strategy_id", sa.String(36), sa.ForeignKey("strategies.strategy_id"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("parameter_schema", sa.JSON(), nullable=False),
        sa.Column("default_parameters", sa.JSON(), nullable=False),
        sa.Column("execution_mode", sa.String(32), nullable=False, server_default="controlled"),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("strategy_id", "version_number", name="uq_strategy_version_number"),
        sa.UniqueConstraint("strategy_id", "source_sha256", name="uq_strategy_source_hash"),
    )
    op.create_foreign_key(
        "fk_strategy_current_version", "strategies", "strategy_versions",
        ["current_version_id"], ["strategy_version_id"], use_alter=True,
    )
    op.create_table(
        "tasks",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("app_users.user_id"), nullable=False),
        sa.Column("task_type", sa.String(32), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(64), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lease_owner", sa.String(128)),
        sa.Column("lease_expires_at_utc", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at_utc", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("experiment_id", sa.String(36)),
        sa.Column("error", sa.JSON()),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at_utc", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("owner_id", "task_type", "idempotency_key", name="uq_task_idempotency"),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="ck_task_progress"),
        sa.CheckConstraint(
            "status IN ('queued','claimed','running','finalizing','completed','failed',"
            "'cancelling','cancelled')",
            name="ck_task_status",
        ),
    )
    op.create_index("ix_tasks_claim", "tasks", ["status", "lease_expires_at_utc", "created_at_utc"])
    op.create_table(
        "task_events",
        sa.Column("event_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.task_id"), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_task_events_cursor", "task_events", ["task_id", "event_id"])
    op.create_table(
        "experiments",
        sa.Column("experiment_id", sa.String(36), primary_key=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.task_id"), nullable=False, unique=True),
        sa.Column("strategy_version_id", sa.String(36), sa.ForeignKey("strategy_versions.strategy_version_id"), nullable=False),
        sa.Column("data_snapshot_id", sa.String(36), nullable=False),
        sa.Column("benchmark_instrument_id", sa.String(36), nullable=False),
        sa.Column("deterministic_result_hash", sa.String(64), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("artifact_relative_path", sa.Text(), nullable=False),
        sa.Column("presentation_manifest", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "experiment_artifacts",
        sa.Column("artifact_id", sa.String(36), primary_key=True),
        sa.Column("experiment_id", sa.String(36), sa.ForeignKey("experiments.experiment_id"), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("row_count", sa.BigInteger()),
        sa.Column("schema_metadata", sa.JSON(), nullable=False),
        sa.UniqueConstraint("experiment_id", "kind", name="uq_experiment_artifact_kind"),
    )
    op.create_foreign_key(
        "fk_tasks_experiment", "tasks", "experiments",
        ["experiment_id"], ["experiment_id"], use_alter=True,
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_m4_immutable_change() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'M4 immutable record cannot be changed'; END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER strategy_versions_immutable
        BEFORE UPDATE OR DELETE ON strategy_versions
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        CREATE TRIGGER experiments_immutable
        BEFORE UPDATE OR DELETE ON experiments
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS experiments_immutable ON experiments")
    op.execute("DROP TRIGGER IF EXISTS strategy_versions_immutable ON strategy_versions")
    op.execute("DROP FUNCTION IF EXISTS reject_m4_immutable_change()")
    op.execute("ALTER TABLE tasks DROP CONSTRAINT IF EXISTS fk_tasks_experiment")
    op.drop_table("experiment_artifacts")
    op.drop_table("experiments")
    op.drop_index("ix_task_events_cursor", table_name="task_events")
    op.drop_table("task_events")
    op.drop_index("ix_tasks_claim", table_name="tasks")
    op.drop_table("tasks")
    op.drop_constraint("fk_strategy_current_version", "strategies", type_="foreignkey")
    op.drop_table("strategy_versions")
    op.drop_table("strategies")
    op.drop_table("user_sessions")
    op.drop_table("app_users")
