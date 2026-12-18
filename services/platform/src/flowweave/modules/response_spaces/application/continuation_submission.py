"""Submit a continuation through the shared durable native-message fence."""

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations, message_submissions
from flowweave.modules.response_spaces.application.continuation_outcome import continuation_action
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.shared.errors import DomainError

logger = logging.getLogger(__name__)


def submit_continuation(
    sessions: Callable[[], Session],
    *,
    workspace_id: str,
    binding_id: str,
    batch_id: str,
    content: str,
    submission_namespace: str = "response-triage-continuation",
) -> dict[str, Any]:
    """Caller must first persist batch scope and update the idle native grant.

    Uses a stable submission identity and independently committed fence. Never
    retries an irreversible append merely because its HTTP result was lost.
    """
    if submission_namespace not in {
        "response-triage-continuation",
        "response-handler-continuation",
    }:
        raise ValueError("Unsupported response submission namespace")
    submission_id = f"{submission_namespace}:{batch_id}"
    with sessions() as db:
        try:
            state = message_submissions.status(db, binding_id, submission_id)
        except DomainError as exc:
            if exc.code != "AGENT_MESSAGE_SUBMISSION_NOT_FOUND":
                raise
            state = None
        action = continuation_action(state)
        if action == "ADOPT":
            return {"accepted": True, "cursor": state["event_id"], "already_delivered": True}
        if action == "WAIT":
            raise TaskDeferred("RESPONSE_TRIAGE_MESSAGE_RECONCILIATION_REQUIRED", delay_seconds=15)
        message_submissions.begin(db, binding_id, submission_id)
        db.commit()
    fence = message_submissions.DispatchFence(sessions, binding_id, submission_id)
    try:
        with message_submissions.fenced(fence), sessions() as db:
            result = conversations.message(db, workspace_id, binding_id, content)
            db.commit()
            return result
    except BaseException:
        # The shared dispatch ledger already records DELIVERED/AMBIGUOUS at
        # native append. Only a still-PREPARING record can be discarded safely.
        try:
            with sessions() as db:
                message_submissions.discard_preparation(db, binding_id, submission_id)
                db.commit()
        except Exception:
            # Preserve the native outcome; cleanup failure must not turn an
            # ambiguous append into a different apparent delivery error.
            logger.warning("response_continuation_preparation_cleanup_failed")
        raise
