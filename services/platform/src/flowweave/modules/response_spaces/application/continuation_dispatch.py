"""Continue a prepared batch on its existing native triage conversation."""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import message_submissions
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.response_spaces.application.batch_configuration import (
    resolve_batch_configuration,
)
from flowweave.modules.response_spaces.application.continuation_outcome import continuation_action
from flowweave.modules.response_spaces.application.continuation_submission import (
    submit_continuation,
)
from flowweave.modules.response_spaces.application.native_tools import update_native_access
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseTriageBatch,
    ResponseTriageSession,
)
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.errors import DomainError


def dispatch_continuation(db: Session, batch_id: str, sessions: Callable[[], Session]) -> dict:
    owner = current_user_id()
    batch = db.scalar(
        select(ResponseTriageBatch)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.id == batch_id,
        )
        .with_for_update()
    )
    if batch is None:
        raise DomainError("RESPONSE_BATCH_NOT_FOUND", "分诊批次不存在", 404)
    if batch.state in {"RUNNING", "SUCCEEDED"}:
        return {"accepted": True, "already_dispatched": True}
    space = read_space(db, batch.space_id, lock=True)
    if space.status != "ACTIVE":
        raise TaskDeferred("RESPONSE_SPACE_PAUSED", delay_seconds=15)
    segment = db.scalar(
        select(ResponseTriageSession)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == batch.space_id,
            ResponseTriageSession.id == batch.triage_session_id,
        )
        .with_for_update()
    )
    if segment is None or not segment.binding_id or segment.state not in {"WAITING", "ACTIVE"}:
        raise DomainError("RESPONSE_TRIAGE_SEGMENT_INVALID", "分诊会话段不可用", 409)
    binding = db.scalar(
        select(AgentConversationBinding).where(
            AgentConversationBinding.owner_user_id == owner,
            AgentConversationBinding.id == segment.binding_id,
        )
    )
    if binding is None or not binding.workspace_id:
        raise DomainError("RESPONSE_TRIAGE_BINDING_MISSING", "分诊绑定需要核对", 409)
    if batch.state not in {"PENDING", "DISPATCHING"}:
        raise DomainError("RESPONSE_BATCH_DISPATCH_STATE", "批次派发状态无效", 409)
    if batch.state == "DISPATCHING":
        try:
            committed = message_submissions.status(
                db, binding.id, f"response-triage-continuation:{batch_id}"
            )
        except DomainError as exc:
            if exc.code != "AGENT_MESSAGE_SUBMISSION_NOT_FOUND":
                raise
            committed = None
        committed_action = continuation_action(committed)
        if committed_action == "ADOPT":
            # Adoption is a projection repair, not a new execution. Current
            # provider availability must not invalidate a committed native event.
            batch.state = "RUNNING"
            db.flush()
            return {"accepted": True, "cursor": committed["event_id"], "already_delivered": True}
        if committed_action == "WAIT":
            raise TaskDeferred("RESPONSE_TRIAGE_MESSAGE_RECONCILIATION_REQUIRED", delay_seconds=15)
    config = resolve_batch_configuration(db, batch)
    # A new configuration cannot silently alter an existing native session.
    if segment.config_version != batch.configuration_version:
        raise DomainError(
            "RESPONSE_TRIAGE_CONFIGURATION_CHANGED", "分诊配置已改变，需创建接续段", 409
        )
    if (
        binding.model_provider_id != config["model_provider_id"]
        or binding.model_name != config["model_name"]
    ):
        raise DomainError("RESPONSE_TRIAGE_MODEL_CHANGED", "分诊模型与冻结会话不一致", 409)
    if binding.reasoning_effort != config.get("reasoning_effort"):
        raise DomainError(
            "RESPONSE_TRIAGE_REASONING_CHANGED", "思考程度与冻结会话不一致，需创建接续段", 409
        )
    submission_id = f"response-triage-continuation:{batch_id}"
    try:
        status = message_submissions.status(db, binding.id, submission_id)
    except DomainError as exc:
        if exc.code != "AGENT_MESSAGE_SUBMISSION_NOT_FOUND":
            raise
        status = None
    action = continuation_action(status)
    if action == "WAIT":
        raise TaskDeferred("RESPONSE_TRIAGE_MESSAGE_RECONCILIATION_REQUIRED", delay_seconds=15)
    workspace_id, binding_id = binding.workspace_id, binding.id
    if action != "ADOPT":
        if batch.state == "PENDING":
            batch.fencing_generation += 1
        batch.state, segment.state = "DISPATCHING", "ACTIVE"
        db.commit()
        update_native_access(db, batch_id, binding)
    else:
        db.commit()
    result = submit_continuation(
        sessions,
        workspace_id=workspace_id,
        binding_id=binding_id,
        batch_id=batch_id,
        content=(
            f"处理分诊批次 {batch_id}。通过 read_response_context 读取当前 assignment 与 batch。"
            "先逐页读取 issues，并读取候选问题 evidence；"
            "同服务同类故障的重复或升级使用 LINK_ISSUE，"
            "仅独立根因才 CREATE_ISSUE。重复无变化不增加关注，影响扩大或新事实需要关注。"
            "逐页读取事件并为每条事件调用 decide_response_event，"
            "全部完成后调用 complete_response_batch。"
        ),
    )
    db.expire_all()
    current = db.scalar(
        select(ResponseTriageBatch)
        .where(
            ResponseTriageBatch.owner_user_id == owner,
            ResponseTriageBatch.id == batch_id,
        )
        .with_for_update()
    )
    if current is not None and current.state == "DISPATCHING":
        current.state = "RUNNING"
        db.flush()
    return result
