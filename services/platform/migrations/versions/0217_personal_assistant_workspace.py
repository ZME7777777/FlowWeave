"""Persist the isolated work directory used by each personal assistant.

Revision ID: 0217_personal_assistant_workspace
Revises: 0216_terminal_runtime_memory_read_hold
"""

import sqlalchemy as sa
from alembic import op

revision = "0217_personal_assistant_workspace"
down_revision = "0216_terminal_runtime_memory_read_hold"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "personal_assistant_profiles",
        sa.Column("work_directory_id", sa.String(length=36)),
    )
    op.create_index(
        "ix_personal_assistant_profiles_work_directory_id",
        "personal_assistant_profiles",
        ["work_directory_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_personal_assistant_profiles_work_directory_id",
        table_name="personal_assistant_profiles",
    )
    op.drop_column("personal_assistant_profiles", "work_directory_id")
