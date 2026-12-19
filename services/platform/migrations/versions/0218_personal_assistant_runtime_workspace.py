"""Persist the dedicated Runtime Workspace of each personal assistant.

Revision ID: 0218_personal_assistant_runtime_workspace
Revises: 0217_personal_assistant_workspace
"""

import sqlalchemy as sa
from alembic import op

revision = "0218_personal_assistant_runtime_workspace"
down_revision = "0217_personal_assistant_workspace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "personal_assistant_profiles",
        sa.Column("workspace_id", sa.String(length=36)),
    )
    op.create_index(
        "ix_personal_assistant_profiles_workspace_id",
        "personal_assistant_profiles",
        ["workspace_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_personal_assistant_profiles_workspace_id",
        table_name="personal_assistant_profiles",
    )
    op.drop_column("personal_assistant_profiles", "workspace_id")
