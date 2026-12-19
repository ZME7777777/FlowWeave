"""Platform-wide encrypted response listener configuration."""

import sqlalchemy as sa
from alembic import op

revision = "0231_response_listener_bot"
down_revision = "0230_response_work_evaluation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "response_listener_bot",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("app_id", sa.String(120), nullable=False),
        sa.Column("encrypted_app_secret", sa.LargeBinary(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("updated_by_user_id", sa.String(36), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 'singleton'", name="ck_response_listener_singleton"),
        sa.CheckConstraint("row_version >= 1", name="ck_response_listener_version"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM response_listener_bot")):
        raise RuntimeError("Cannot discard configured listener credentials")
    op.drop_table("response_listener_bot")
