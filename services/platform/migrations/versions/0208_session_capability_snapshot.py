"""Prepare independent conversation capability snapshots without rewriting history.

Revision ID: 0208_session_capability_snapshot
Revises: 0207_workspace_git_tokens
"""

import sqlalchemy as sa
from alembic import op

revision = "0208_session_capability_snapshot"
down_revision = "0207_workspace_git_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_conversation_capabilities",
        sa.Column("frozen_snapshot_json", sa.JSON(none_as_null=True), nullable=True),
    )
    op.add_column(
        "agent_conversation_capabilities",
        sa.Column("frozen_snapshot_digest", sa.String(64), nullable=True),
    )
    op.create_check_constraint(
        "ck_conversation_capability_snapshot_pair",
        "agent_conversation_capabilities",
        "(frozen_snapshot_json IS NULL AND frozen_snapshot_digest IS NULL) OR "
        "(frozen_snapshot_json IS NOT NULL AND frozen_snapshot_digest IS NOT NULL)",
    )


def downgrade() -> None:
    # Once repository deletion is enabled, dropping these columns could destroy
    # the only remaining configuration/asset manifest for a live conversation.
    connection = op.get_bind()
    populated = connection.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM agent_conversation_capabilities "
            "WHERE frozen_snapshot_json IS NOT NULL)"
        )
    )
    if populated:
        raise RuntimeError("Cannot discard populated conversation capability snapshots")
    op.drop_constraint(
        "ck_conversation_capability_snapshot_pair",
        "agent_conversation_capabilities",
        type_="check",
    )
    op.drop_column("agent_conversation_capabilities", "frozen_snapshot_digest")
    op.drop_column("agent_conversation_capabilities", "frozen_snapshot_json")
