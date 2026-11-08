"""Record the native delivery outcome of fenced message submissions.

Revision ID: 0203_message_submission_outcome
Revises: 0202_add_oh_fw_v5_protocol_profile
"""

import sqlalchemy as sa
from alembic import op

revision = "0203_message_submission_outcome"
down_revision = "0202_add_oh_fw_v5_protocol_profile"
branch_labels = None
depends_on = None

_TABLE = "agent_message_submissions"
_CHECK = "ck_agent_submission_phase"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("event_id", sa.String(200), nullable=True))
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        "phase IN ('PREPARING', 'DISPATCHING', 'DELIVERED', 'FAILED', 'AMBIGUOUS', 'CANCELLED')",
    )


def downgrade() -> None:
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    # Older code treats every dispatched outcome as an occupied submission.
    op.execute(
        f"UPDATE {_TABLE} SET phase = 'DISPATCHING' "
        "WHERE phase IN ('DELIVERED', 'FAILED', 'AMBIGUOUS')"
    )
    op.create_check_constraint(_CHECK, _TABLE, "phase IN ('PREPARING', 'DISPATCHING', 'CANCELLED')")
    op.drop_column(_TABLE, "event_id")
