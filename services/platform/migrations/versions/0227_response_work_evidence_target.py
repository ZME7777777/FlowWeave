"""Freeze the evidence boundary of each processing assignment."""

import sqlalchemy as sa
from alembic import op

revision = "0227_response_work_evidence_target"
down_revision = "0226_response_issue_work"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Historical boundaries are unknown; do not infer them from current issues.
    op.add_column("response_issue_work", sa.Column("target_evidence_version", sa.Integer()))
    op.create_check_constraint(
        "ck_response_work_evidence_target",
        "response_issue_work",
        "target_evidence_version IS NULL OR target_evidence_version >= 1",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM response_issue_work WHERE target_evidence_version IS NOT NULL"
        )
    ):
        raise RuntimeError("Cannot discard processing evidence boundaries")
    op.drop_constraint("ck_response_work_evidence_target", "response_issue_work", type_="check")
    op.drop_column("response_issue_work", "target_evidence_version")
