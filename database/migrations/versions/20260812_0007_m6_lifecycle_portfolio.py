"""Add M6 strategy lifecycle and immutable portfolio configuration."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260812_0007"
down_revision: str | None = "20260804_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


LIFECYCLE_STATUSES = (
    "IDEA", "RESEARCH", "BACKTEST", "VALIDATED", "SHADOW", "PAPER", "LIVE",
    "DEGRADED", "REJECTED", "RETIRED",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.add_column(
        "strategy_versions",
        sa.Column("parent_strategy_version_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "strategy_versions",
        sa.Column("lineage_kind", sa.String(32), nullable=False, server_default="manual"),
    )
    op.add_column(
        "strategy_versions",
        sa.Column("lineage_metadata", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.create_foreign_key(
        "fk_strategy_version_parent",
        "strategy_versions",
        "strategy_versions",
        ["parent_strategy_version_id"],
        ["strategy_version_id"],
    )
    op.create_check_constraint(
        "ck_strategy_version_lineage_kind",
        "strategy_versions",
        "lineage_kind IN ('manual','mutation','fork','import')",
    )

    op.create_table(
        "strategy_lifecycle_current",
        sa.Column(
            "strategy_version_id",
            sa.String(36),
            sa.ForeignKey("strategy_versions.strategy_version_id"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default="RESEARCH"),
        sa.Column("state_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latest_evaluation_id", sa.String(36)),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"status IN ({_quoted(LIFECYCLE_STATUSES)})",
            name="ck_strategy_lifecycle_status",
        ),
        sa.CheckConstraint("state_revision >= 0", name="ck_strategy_lifecycle_revision"),
    )
    op.create_index(
        "ix_strategy_lifecycle_status",
        "strategy_lifecycle_current",
        ["status", "updated_at_utc"],
    )
    op.create_table(
        "strategy_lifecycle_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column(
            "strategy_version_id",
            sa.String(36),
            sa.ForeignKey("strategy_versions.strategy_version_id"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(32), nullable=False),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("state_revision", sa.Integer(), nullable=False),
        sa.Column("actor_type", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("evaluation_id", sa.String(36)),
        sa.Column("portfolio_version_id", sa.String(36)),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("occurred_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"from_status IN ({_quoted(LIFECYCLE_STATUSES)})",
            name="ck_lifecycle_event_from_status",
        ),
        sa.CheckConstraint(
            f"to_status IN ({_quoted(LIFECYCLE_STATUSES)})",
            name="ck_lifecycle_event_to_status",
        ),
        sa.CheckConstraint("state_revision >= 1", name="ck_lifecycle_event_revision"),
    )
    op.create_index(
        "ix_strategy_lifecycle_events_version",
        "strategy_lifecycle_events",
        ["strategy_version_id", "occurred_at_utc"],
    )
    op.execute(
        """
        INSERT INTO strategy_lifecycle_current(
            strategy_version_id, status, state_revision, reason, updated_at_utc
        )
        SELECT strategy_version_id, 'RESEARCH', 0, '', created_at_utc
        FROM strategy_versions
        ON CONFLICT (strategy_version_id) DO NOTHING
        """
    )

    op.create_table(
        "portfolios",
        sa.Column("portfolio_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("app_users.user_id"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("current_version_id", sa.String(36)),
        sa.Column("paper_account_id", sa.String(36)),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", "name", name="uq_portfolio_owner_name"),
        sa.CheckConstraint("status IN ('draft','active','retired')", name="ck_portfolio_status"),
    )
    op.create_table(
        "portfolio_versions",
        sa.Column("portfolio_version_id", sa.String(36), primary_key=True),
        sa.Column(
            "portfolio_id",
            sa.String(36),
            sa.ForeignKey("portfolios.portfolio_id"),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("allocator", sa.JSON(), nullable=False),
        sa.Column("risk_config", sa.JSON(), nullable=False),
        sa.Column("execution_rule_version", sa.String(64), nullable=False),
        sa.Column("fee_version", sa.String(64), nullable=False),
        sa.Column("config_sha256", sa.String(64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("portfolio_id", "version_number", name="uq_portfolio_version_number"),
        sa.UniqueConstraint("portfolio_id", "config_sha256", name="uq_portfolio_version_hash"),
        sa.CheckConstraint("version_number >= 1", name="ck_portfolio_version_number"),
        sa.CheckConstraint(
            "mode IN ('draft','active','retired')", name="ck_portfolio_version_mode"
        ),
    )
    op.create_foreign_key(
        "fk_portfolio_current_version",
        "portfolios",
        "portfolio_versions",
        ["current_version_id"],
        ["portfolio_version_id"],
        use_alter=True,
    )
    op.create_table(
        "portfolio_members",
        sa.Column("portfolio_version_id", sa.String(36), nullable=False),
        sa.Column("strategy_version_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("target_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("min_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("max_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(
            ["portfolio_version_id"], ["portfolio_versions.portfolio_version_id"],
            name="fk_portfolio_member_version",
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"], ["strategy_versions.strategy_version_id"],
            name="fk_portfolio_member_strategy_version",
        ),
        sa.PrimaryKeyConstraint("portfolio_version_id", "strategy_version_id"),
        sa.CheckConstraint("mode IN ('shadow','paper')", name="ck_portfolio_member_mode"),
        sa.CheckConstraint(
            "target_weight >= 0 AND target_weight <= 1", name="ck_member_target_weight"
        ),
        sa.CheckConstraint(
            "min_weight >= 0 AND min_weight <= max_weight", name="ck_member_min_weight"
        ),
        sa.CheckConstraint(
            "target_weight >= min_weight AND target_weight <= max_weight",
            name="ck_member_weight_bounds",
        ),
    )
    op.execute(
        """
        CREATE TRIGGER portfolio_versions_immutable
        BEFORE UPDATE OR DELETE ON portfolio_versions
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        CREATE TRIGGER portfolio_members_immutable
        BEFORE UPDATE OR DELETE ON portfolio_members
        FOR EACH ROW EXECUTE FUNCTION reject_m4_immutable_change();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS portfolio_members_immutable ON portfolio_members")
    op.execute("DROP TRIGGER IF EXISTS portfolio_versions_immutable ON portfolio_versions")
    op.drop_table("portfolio_members")
    op.drop_constraint("fk_portfolio_current_version", "portfolios", type_="foreignkey")
    op.drop_table("portfolio_versions")
    op.drop_table("portfolios")
    op.drop_index("ix_strategy_lifecycle_events_version", table_name="strategy_lifecycle_events")
    op.drop_table("strategy_lifecycle_events")
    op.drop_index("ix_strategy_lifecycle_status", table_name="strategy_lifecycle_current")
    op.drop_table("strategy_lifecycle_current")
    op.drop_constraint("ck_strategy_version_lineage_kind", "strategy_versions", type_="check")
    op.drop_constraint("fk_strategy_version_parent", "strategy_versions", type_="foreignkey")
    op.drop_column("strategy_versions", "lineage_metadata")
    op.drop_column("strategy_versions", "lineage_kind")
    op.drop_column("strategy_versions", "parent_strategy_version_id")
