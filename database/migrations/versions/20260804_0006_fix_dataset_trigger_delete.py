"""Fix the dataset-version immutable trigger so quarantined rows can be removed."""

from collections.abc import Sequence

from alembic import op

revision: str = "20260804_0006"
down_revision: str | None = "20260804_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The original trigger returned NEW inside a BEFORE DELETE hook, which is
    # NULL for DELETE statements and silently cancels the deletion of every
    # non-published row. RETURN OLD permits deletes while UPDATEs still pass
    # the new row through.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_published_dataset_version_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF OLD.status = 'published' THEN
                RAISE EXCEPTION 'published dataset versions are immutable';
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_published_dataset_version_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF OLD.status = 'published' THEN
                RAISE EXCEPTION 'published dataset versions are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
