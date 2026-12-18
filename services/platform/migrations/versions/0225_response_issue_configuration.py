"""Preserve the handler configuration chosen when an issue was created."""

import sqlalchemy as sa
from alembic import op

revision = "0225_response_issue_configuration"
down_revision = "0224_response_batch_configuration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL marks historical issues whose original configuration is unknown.
    # Never infer their configuration from mutable present-day space defaults.
    op.add_column(
        "response_issues",
        sa.Column("handler_configuration_snapshot_json", sa.JSON(none_as_null=True)),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM response_issues "
            "WHERE handler_configuration_snapshot_json IS NOT NULL"
        )
    ):
        raise RuntimeError("Cannot discard frozen issue handler configurations")
    op.drop_column("response_issues", "handler_configuration_snapshot_json")
