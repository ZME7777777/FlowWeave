"""Link proactive proposals to durable personal assistant events.

Revision ID: 0214_personal_assistant_event_proposals
Revises: 0213_personal_assistant_event_pool
"""

import sqlalchemy as sa
from alembic import op

revision = "0214_personal_assistant_event_proposals"
down_revision = "0213_personal_assistant_event_pool"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("personal_assistant_proposals", sa.Column("event_id", sa.String(36)))
    op.create_index(
        "ix_personal_assistant_proposals_event_id",
        "personal_assistant_proposals",
        ["event_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_personal_assistant_proposals_event_id", "personal_assistant_proposals")
    op.drop_column("personal_assistant_proposals", "event_id")
