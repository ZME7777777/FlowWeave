"""Add lifecycle scheduling fields to personal assistant events.

Revision ID: 0215_personal_assistant_event_lifecycle
Revises: 0214_personal_assistant_event_proposals
"""

import sqlalchemy as sa
from alembic import op

revision = "0215_personal_assistant_event_lifecycle"
down_revision = "0214_personal_assistant_event_proposals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "personal_assistant_events", sa.Column("next_action_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "personal_assistant_events",
        sa.Column("notification_stage", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("personal_assistant_events", sa.Column("last_action_reason", sa.String(80)))
    op.create_index(
        "ix_personal_assistant_events_next_action_at",
        "personal_assistant_events",
        ["next_action_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_personal_assistant_events_next_action_at", "personal_assistant_events")
    op.drop_column("personal_assistant_events", "last_action_reason")
    op.drop_column("personal_assistant_events", "notification_stage")
    op.drop_column("personal_assistant_events", "next_action_at")
