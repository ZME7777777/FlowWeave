"""Persist retryable proactive-signal evaluation state.

Revision ID: 0212_personal_assistant_signal_evaluation
Revises: 0211_personal_assistant_product
"""

import sqlalchemy as sa
from alembic import op

revision = "0212_personal_assistant_signal_evaluation"
down_revision = "0211_personal_assistant_product"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "personal_assistant_signals",
        sa.Column("evaluation_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "personal_assistant_signals",
        sa.Column("evaluation_after", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "personal_assistant_signals",
        sa.Column("evaluation_error_code", sa.String(length=100)),
    )
    op.add_column(
        "personal_assistant_signals",
        sa.Column("evaluated_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_personal_assistant_signals_evaluation_after",
        "personal_assistant_signals",
        ["evaluation_after"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_personal_assistant_signals_evaluation_after",
        table_name="personal_assistant_signals",
    )
    op.drop_column("personal_assistant_signals", "evaluated_at")
    op.drop_column("personal_assistant_signals", "evaluation_error_code")
    op.drop_column("personal_assistant_signals", "evaluation_after")
    op.drop_column("personal_assistant_signals", "evaluation_attempts")
