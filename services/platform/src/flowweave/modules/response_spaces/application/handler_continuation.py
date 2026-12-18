"""Deliver a new frozen evidence target to the issue's existing native Binding."""

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from flowweave.modules.agent_sessions.application import message_submissions
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.response_spaces.application.continuation_outcome import continuation_action
from flowweave.modules.response_spaces.application.continuation_submission import (
    submit_continuation,
)
from flowweave.modules.response_spaces.application.handler_configuration import (
    resolve_handler_configuration,
)
from flowweave.modules.response_spaces.application.handler_native_tools import update_native_access
from flowweave.modules.response_spaces.application.issues import issue
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def dispatch_continuation(db: Session, work_id: str) -> dict:
    owner = current_user_id()
    work = db.scalar(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == owner,
            ResponseIssueWork.id == work_id,
        )
        .with_for_update()
    )
    if work is None:
        raise DomainError("RESPONSE_ISSUE_WORK_NOT_FOUND", "处理任务不存在", 404)
    if work.state in {"RUNNING", "SUCCEEDED"}:
        return {"accepted": True, "already_dispatched": True}
    if read_space(db, work.space_id, lock=True).status != "ACTIVE":
        raise TaskDeferred("RESPONSE_SPACE_PAUSED", 15)
    item = issue(db, work.space_id, work.issue_id, lock=True)
    if work.state not in {"PENDING", "DISPATCHING"} or item.status in {
        "CLOSED",
        "MERGED",
        "RESOLVED",
    }:
        raise DomainError("RESPONSE_WORK_DISPATCH_STATE", "处理任务不可继续", 409)
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == item.primary_binding_id,
        )
    )
    if (
        binding is None
        or not binding.workspace_id
        or (work.binding_id is not None and work.binding_id != binding.id)
    ):
        raise DomainError("RESPONSE_HANDLER_BINDING_MISMATCH", "处理会话身份需要核对", 409)
    submission_id = f"response-handler-continuation:{work.id}"
    try:
        status = message_submissions.status(db, binding.id, submission_id)
    except DomainError as exc:
        if exc.code != "AGENT_MESSAGE_SUBMISSION_NOT_FOUND":
            raise
        status = None
    action = continuation_action(status)
    if action == "WAIT":
        raise TaskDeferred("RESPONSE_HANDLER_MESSAGE_RECONCILIATION_REQUIRED", 15)
    if action == "ADOPT":
        work.state = "RUNNING"
        db.flush()
        return {"accepted": True, "already_delivered": True, "cursor": status["event_id"]}
    config = resolve_handler_configuration(db, item)
    if (
        binding.model_provider_id != config["model_provider_id"]
        or binding.model_name != config["model_name"]
        or binding.reasoning_effort != config.get("reasoning_effort")
    ):
        raise DomainError("RESPONSE_HANDLER_CONFIGURATION_CHANGED", "处理配置与会话不一致", 409)
    engine = db.get_bind()
    if not isinstance(engine, Engine):
        raise DomainError("RESPONSE_DISPATCH_SESSION_FACTORY_REQUIRED", "需要独立控制连接", 503)
    binding_id, workspace_id = binding.id, binding.workspace_id
    work.binding_id, work.state = binding_id, "DISPATCHING"
    db.commit()
    update_native_access(db, work_id, binding)
    result = submit_continuation(
        sessionmaker(bind=engine, expire_on_commit=False),
        workspace_id=workspace_id,
        binding_id=binding_id,
        batch_id=work_id,
        submission_namespace="response-handler-continuation",
        content=(
            f"处理任务 {work_id}。通过 read_response_issue 读取 assignment、issue 和 evidence。"
            "按分页读取并评估本轮全部证据，完成调查和验证后调用 complete_response_work。"
        ),
    )
    db.expire_all()
    current = db.scalar(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == owner,
            ResponseIssueWork.id == work_id,
        )
        .with_for_update()
    )
    if current is not None and current.binding_id == binding_id and current.state == "DISPATCHING":
        current.state = "RUNNING"
        db.flush()
    return result
