"""Stop the retired dedicated personal-assistant Runtime host.

Revision ID: 0219_stop_legacy_personal_assistant_runtime
Revises: 0218_personal_assistant_runtime_workspace
"""

import sqlalchemy as sa
from alembic import op

revision = "0219_stop_legacy_personal_assistant_runtime"
down_revision = "0218_personal_assistant_runtime_workspace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The 0218 design created one Agent Workspace/Runtime per personal
    # assistant. Personal assistants now reuse the user's normal Runtime and
    # isolate files by directory. Keep the erroneous Workspace and its data as
    # an audit record, but stop it from being provisioned or recovered.
    op.execute(
        sa.text(
            "UPDATE agent_workspaces "
            # ``MAINTENANCE`` is the non-running state allowed by the
            # AgentWorkspace desired-state constraint. Runtime provisioning
            # only accepts ``RUNNING`` workspaces.
            "SET desired_state = 'MAINTENANCE' "
            "WHERE scope_key LIKE 'personal-assistant:%'"
        )
    )


def downgrade() -> None:
    # Do not automatically restart retired Runtime hosts on rollback.
    pass
