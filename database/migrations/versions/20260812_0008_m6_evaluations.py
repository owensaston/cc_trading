"""Persist immutable M6 strategy evaluations and their experiment inputs."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260812_0008"
down_revision: str | None = "20260812_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "strategy_evaluations",
        sa.Column("evaluation_id", sa.String(36), primary_key=True),
        sa.Column(
            "task_id", sa.String(36), sa.ForeignKey("tasks.task_id"), nullable=False, unique=True
        ),
        sa.Column(
            "strategy_version_id",
            sa.String(36),
            sa.ForeignKey("strategy_versions.strategy_version_id"),
            nullable=False,
        ),
        sa.Column("policy_version", sa.String(64), nullable=False),
        sa.Column("calculator_version", sa.String(64), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("input_manifest", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("gates", sa.JSON(), nullable=False),
        sa.Column("score", sa.Numeric(30, 10)),
        sa.Column("score_components", sa.JSON(), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="completed"),
        sa.Column("artifact_relative_path", sa.Text(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("verdict IN ('PASS','RESEARCH','REJECT')", name="ck_evaluation_verdict"),
        sa.CheckConstraint("status IN ('completed','failed')", name="ck_evaluation_status"),
    )
    op.create_index(
        "ix_strategy_evaluations_strategy_created",
        "strategy_evaluations",
        ["strategy_version_id", "created_at_utc"],
    )
    op.create_table(
        "strategy_evaluation_runs",
        sa.Column("evaluation_id", sa.String(36), nullable=False),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("data_snapshot_id", sa.String(36), nullable=False),
        sa.Column("deterministic_result_hash", sa.String(64), nullable=False),
        sa.Column("observations", sa.Integer(), nullable=False),
        sa.Column("run_manifest", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["strategy_evaluations.evaluation_id"],
            name="fk_evaluation_run_evaluation",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["experiments.experiment_id"],
            name="fk_evaluation_run_experiment",
        ),
        sa.PrimaryKeyConstraint("evaluation_id", "experiment_id", "role"),
        sa.CheckConstraint(
            "role IN ('train','validation','test','walk_forward','cost_stress','capacity',"
            "'regime_stress')",
            name="ck_evaluation_run_role",
        ),
        sa.CheckConstraint("observations >= 0", name="ck_evaluation_run_observations"),
    )
    op.execute(
        """
        CREATE TRIGGER strategy_evaluations_immutable
        BEFORE UPDATE OR DELETE ON strategy_evaluations
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        CREATE TRIGGER strategy_evaluation_runs_immutable
        BEFORE UPDATE OR DELETE ON strategy_evaluation_runs
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS strategy_evaluation_runs_immutable ON strategy_evaluation_runs"
    )
    op.execute("DROP TRIGGER IF EXISTS strategy_evaluations_immutable ON strategy_evaluations")
    op.drop_table("strategy_evaluation_runs")
    op.drop_index("ix_strategy_evaluations_strategy_created", table_name="strategy_evaluations")
    op.drop_table("strategy_evaluations")
