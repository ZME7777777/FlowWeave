"""Track evidence actually delivered to the assigned processing Agent."""

import sqlalchemy as sa
from alembic import op

revision = "0229_response_evidence_delivery"
down_revision = "0228_response_handler_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "response_issue_work",
        sa.Column("delivered_evidence_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.alter_column("response_issue_work", "delivered_evidence_version", server_default=None)
    op.create_check_constraint(
        "ck_response_work_delivered_evidence",
        "response_issue_work",
        "delivered_evidence_version >= 0 AND (target_evidence_version IS NULL OR "
        "delivered_evidence_version <= target_evidence_version)",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT count(*) FROM response_issue_work WHERE delivered_evidence_version > 0")
    ):
        raise RuntimeError("Cannot discard evidence delivery acknowledgements")
    op.drop_constraint("ck_response_work_delivered_evidence", "response_issue_work", type_="check")
    op.drop_column("response_issue_work", "delivered_evidence_version")
