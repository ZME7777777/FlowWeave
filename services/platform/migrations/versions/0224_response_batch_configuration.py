"""Freeze configuration selected when a response batch is prepared."""

import sqlalchemy as sa
from alembic import op

revision = "0224_response_batch_configuration"
down_revision = "0223_response_tool_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("response_triage_batches", sa.Column("configuration_snapshot_json", sa.JSON()))
    op.add_column("response_triage_batches", sa.Column("configuration_version", sa.Integer()))
    # Historical batches remain explicitly unknown; never infer a past snapshot
    # from today's editable defaults.
    op.create_check_constraint(
        "ck_response_batch_configuration_pair",
        "response_triage_batches",
        "(configuration_snapshot_json IS NULL AND configuration_version IS NULL) OR "
        "(configuration_snapshot_json IS NOT NULL AND configuration_version IS NOT NULL "
        "AND configuration_version >= 1)",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM response_triage_batches "
            "WHERE configuration_snapshot_json IS NOT NULL"
        )
    ):
        raise RuntimeError("Cannot discard frozen response batch configurations")
    op.drop_constraint(
        "ck_response_batch_configuration_pair", "response_triage_batches", type_="check"
    )
    op.drop_column("response_triage_batches", "configuration_version")
    op.drop_column("response_triage_batches", "configuration_snapshot_json")
