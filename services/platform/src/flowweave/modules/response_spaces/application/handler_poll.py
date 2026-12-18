"""Release a processing execution fence only after formal native termination."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.response_spaces.application.triage_readiness import disposition
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseHandlerGrant,
    ResponseIssueWork,
)
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def poll_completed_work(db: Session, work_id: str) -> None:
    owner = current_user_id()
    work = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == owner, ResponseIssueWork.id == work_id
        )
    )
    if work is None or work.state not in {"DISPATCHING", "RUNNING"}:
        return
    grant = db.scalar(
        select(ResponseHandlerGrant).where(
            ResponseHandlerGrant.owner_user_id == owner,
            ResponseHandlerGrant.space_id == work.space_id,
            ResponseHandlerGrant.work_id == work.id,
        )
    )
    if (
        grant is None
        or grant.revoked_at is None
        or work.evaluated_at is None
        or work.binding_id != grant.binding_id
    ):
        raise DomainError("RESPONSE_HANDLER_COMPLETION_UNCONFIRMED", "处理完成回执需要核对", 409)
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == work.binding_id,
        )
    )
    if binding is None or not binding.workspace_id:
        raise DomainError("RESPONSE_HANDLER_BINDING_MISSING", "处理绑定需要核对", 409)
    binding_id, workspace_id, space_id = binding.id, binding.workspace_id, work.space_id
    db.commit()
    try:
        readiness = conversations.input_readiness(db, workspace_id, binding_id)
    except DomainError as exc:
        if exc.status >= 500:
            raise TaskDeferred("RESPONSE_HANDLER_READINESS_UNAVAILABLE", 15) from None
        raise
    action = disposition(readiness, batch_completed=True)
    if action == "WAIT":
        raise TaskDeferred("RESPONSE_HANDLER_NATIVE_STILL_ACTIVE", 5)
    db.expire_all()
    current = db.scalar(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == owner,
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.id == work_id,
        )
        .with_for_update()
    )
    if (
        current is None
        or current.binding_id != binding_id
        or current.state not in {"DISPATCHING", "RUNNING"}
        or current.evaluated_at is None
    ):
        return
    current.state = "FAILED" if action == "NEEDS_REVIEW" else "SUCCEEDED"
    if action == "NEEDS_REVIEW":
        current.last_error_code = "RESPONSE_HANDLER_NATIVE_ERROR_AFTER_COMPLETION"
    db.flush()
