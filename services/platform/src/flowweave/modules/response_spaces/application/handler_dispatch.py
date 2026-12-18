"""Initial issue processing through the shared formal native bootstrap."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_workspaces.infrastructure.models import AgentWorkspaceRuntime
from flowweave.modules.response_spaces.application.directories import ensure_directory
from flowweave.modules.response_spaces.application.handler_configuration import (
    resolve_handler_configuration,
)
from flowweave.modules.response_spaces.application.issues import issue
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import uid
from flowweave.shared.errors import DomainError


def dispatch_initial_work(db: Session, work_id: str) -> dict:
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
        raise DomainError("RESPONSE_ISSUE_WORK_NOT_FOUND", "问题处理任务不存在", 404)
    if work.state in {"RUNNING", "SUCCEEDED"}:
        return {"accepted": True, "already_dispatched": True}
    space = read_space(db, work.space_id, lock=True)
    if space.status != "ACTIVE":
        raise DomainError("RESPONSE_SPACE_PAUSED", "响应空间未启用", 409)
    item = issue(db, work.space_id, work.issue_id, lock=True)
    if work.state not in {"PENDING", "DISPATCHING"}:
        raise DomainError("RESPONSE_WORK_DISPATCH_STATE", "处理任务状态不允许派发", 409)
    if item.status in {"CLOSED", "MERGED", "RESOLVED"}:
        raise DomainError("RESPONSE_ISSUE_NOT_PROCESSABLE", "问题当前不可自动处理", 409)
    if item.primary_binding_id:
        # The earliest intent owns bootstrap even after reserving its Binding.
        first_id = db.scalar(
            select(ResponseIssueWork.id)
            .where(
                ResponseIssueWork.owner_user_id == owner,
                ResponseIssueWork.space_id == work.space_id,
                ResponseIssueWork.issue_id == item.id,
            )
            .order_by(ResponseIssueWork.target_attention_version)
            .limit(1)
        )
        if first_id != work.id:
            from flowweave.modules.response_spaces.application.handler_continuation import (
                dispatch_continuation,
            )

            return dispatch_continuation(db, work_id)
    if work.state == "DISPATCHING" and (
        not work.binding_id or work.binding_id != item.primary_binding_id
    ):
        raise DomainError("RESPONSE_HANDLER_BINDING_MISMATCH", "处理会话身份需要核对", 409)
    config = resolve_handler_configuration(db, item)
    directory = ensure_directory(db, work.space_id, item.id, kind="issues")
    runtime = db.scalar(
        select(AgentWorkspaceRuntime).where(
            AgentWorkspaceRuntime.workspace_id == directory["workspace_id"]
        )
    )
    if runtime is None or runtime.status != "ACTIVE":
        db.commit()
        raise DomainError("RESPONSE_RUNTIME_NOT_READY", "响应运行环境正在准备", 409)
    if item.primary_binding_id is None:
        item.primary_binding_id = uid()
        item.row_version += 1
    work.binding_id = item.primary_binding_id
    work.state = "DISPATCHING"
    binding_id = work.binding_id
    db.commit()
    result = conversations.bootstrap_conversation(
        db,
        directory["workspace_id"],
        work_directory_id=directory["work_directory_id"],
        conversation_id=binding_id,
        model_provider_id=config["model_provider_id"],
        model_name=config["model_name"],
        reasoning_effort=config.get("reasoning_effort"),
        capability_version_ids=tuple(config["capability_version_ids"]),
        credential_ids=tuple(config["credential_ids"]),
        content=(
            f"处理任务 {work_id}。先通过 read_response_issue 读取 assignment、issue 和 evidence。"
            "按分页读取并评估本轮全部证据，完成调查和验证后调用 complete_response_work。"
            "仅评估本轮冻结范围，后续证据由调度器另行安排。"
        ),
        idempotency_key=f"response-handler-bootstrap:{work_id}",
        system_message_suffix_append=config.get("instructions", ""),
        response_issue_work_id=work_id,
        interactive=False,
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
    if current is not None and current.state == "DISPATCHING":
        current.state = "RUNNING"
        db.flush()
    return result
