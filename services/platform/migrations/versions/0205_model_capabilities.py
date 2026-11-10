"""Add global, provider-independent model capability overrides.

Revision ID: 0205_model_capabilities
Revises: 0204_case_flow_run_ownership
"""

import sqlalchemy as sa
from alembic import op

revision = "0205_model_capabilities"
down_revision = "0204_case_flow_run_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Shared by every user and provider: one model name is one model. Like
    # other shared catalog tables, it has no row-level tenant policy.
    op.create_table(
        "model_capabilities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("model_name", sa.String(240), nullable=False),
        sa.Column("supports_vision", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("model_name", name="uq_model_capability_name"),
    )
    op.create_index("ix_model_capabilities_owner_user_id", "model_capabilities", ["owner_user_id"])


def downgrade() -> None:
    op.drop_index("ix_model_capabilities_owner_user_id", table_name="model_capabilities")
    op.drop_table("model_capabilities")
