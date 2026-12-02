"""Store managed Git tokens directly on user workspace bindings.

Revision ID: 0207_workspace_git_tokens
Revises: 0206_agent_workspace_git_credential_bindings
"""

import sqlalchemy as sa
from alembic import op

revision = "0207_workspace_git_tokens"
down_revision = "0206_agent_workspace_git_credential_bindings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_workspace_git_credential_bindings",
        sa.Column("encrypted_token", sa.LargeBinary(), nullable=True),
    )
    op.execute("DELETE FROM agent_workspace_git_credential_bindings")
    op.alter_column("agent_workspace_git_credential_bindings", "encrypted_token", nullable=False)
    op.drop_index("ix_agent_workspace_git_credential_bindings_credential_id")
    op.drop_column("agent_workspace_git_credential_bindings", "credential_id")
    op.drop_column("agent_workspace_git_credential_bindings", "token_username")


def downgrade() -> None:
    raise RuntimeError("Direct Git tokens cannot be restored to generic credential records")
