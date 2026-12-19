"""Allow bounded read-only memory hydration of terminal Runtimes.

Revision ID: 0216_terminal_runtime_memory_read_hold
Revises: 0215_personal_assistant_event_lifecycle
"""

import sqlalchemy as sa
from alembic import op

revision = "0216_terminal_runtime_memory_read_hold"
down_revision = "0215_personal_assistant_event_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "flow_run_runtimes",
        sa.Column("memory_read_hold_until", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("flow_run_runtimes", "memory_read_hold_until")
