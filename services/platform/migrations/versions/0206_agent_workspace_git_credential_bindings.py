"""Persist user-scoped managed Git credential bindings.

Revision ID: 0206_agent_workspace_git_credential_bindings
Revises: 0205_model_capabilities
"""

import sqlalchemy as sa
from alembic import op

revision = "0206_agent_workspace_git_credential_bindings"
down_revision = "0205_model_capabilities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_workspace_git_credential_bindings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("repository_url", sa.String(length=2048), nullable=False),
        sa.Column("credential_id", sa.String(length=36), nullable=False),
        sa.Column("token_username", sa.String(length=320), nullable=False, server_default="git"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_user_id",
            "workspace_id",
            "repository_url",
            name="uq_agent_workspace_git_credential_binding_owner_url",
        ),
    )
    op.create_index(
        "ix_agent_workspace_git_credential_bindings_owner_user_id",
        "agent_workspace_git_credential_bindings",
        ["owner_user_id"],
    )
    op.create_index(
        "ix_agent_workspace_git_credential_bindings_workspace_id",
        "agent_workspace_git_credential_bindings",
        ["workspace_id"],
    )
    op.create_index(
        "ix_agent_workspace_git_credential_bindings_credential_id",
        "agent_workspace_git_credential_bindings",
        ["credential_id"],
    )
    op.execute("ALTER TABLE agent_workspace_git_credential_bindings ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY agent_workspace_git_credential_bindings_user_isolation "
        "ON agent_workspace_git_credential_bindings USING "
        "(owner_user_id = current_setting('flowweave.user_id', true) "
        "OR current_setting('flowweave.bypass', true) = 'on') WITH CHECK "
        "(owner_user_id = current_setting('flowweave.user_id', true) "
        "OR current_setting('flowweave.bypass', true) = 'on')"
    )


def downgrade() -> None:
    op.drop_table("agent_workspace_git_credential_bindings")
