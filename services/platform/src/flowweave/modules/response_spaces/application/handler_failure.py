"""Project exhausted dispatch without guessing whether a native append occurred."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
from flowweave.modules.users.application.security import current_user_id


def record_dispatch_failure(db: Session, work_id: str, idempotency_key: str) -> None:
    if idempotency_key != f"response-handler:{work_id}":
        return
    work = db.scalar(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.id == work_id,
        )
        .with_for_update()
    )
    if work is None or work.state not in {"PENDING", "DISPATCHING"}:
        return
    if work.state == "PENDING":
        work.state = "FAILED"
        work.last_error_code = "RESPONSE_HANDLER_DISPATCH_EXHAUSTED"
    else:
        from flowweave.modules.agent_sessions.infrastructure.models import AgentMessageSubmission

        submission = db.scalar(
            select(AgentMessageSubmission).where(
                AgentMessageSubmission.owner_user_id == current_user_id(),
                AgentMessageSubmission.binding_id == work.binding_id,
                AgentMessageSubmission.submission_id == f"response-handler-continuation:{work_id}",
            )
        )
        if (
            submission is not None
            and submission.phase == "DELIVERED"
            and isinstance(submission.event_id, str)
            and submission.event_id.strip()
        ):
            # The formal event identity proves append committed despite the
            # failed dispatch task. Adopt it without sending another message.
            work.state = "RUNNING"
            work.last_error_code = None
            db.flush()
            return
        # Bootstrap/append may have succeeded despite a lost HTTP response.
        # UNKNOWN retains the issue's active fence pending native reconciliation.
        work.state = "UNKNOWN"
        work.last_error_code = "RESPONSE_HANDLER_DISPATCH_OUTCOME_UNKNOWN"
    db.flush()
