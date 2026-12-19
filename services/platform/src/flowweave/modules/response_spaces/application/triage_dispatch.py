"""Initial native dispatch for a prepared triage segment.

Continuation of an already bound segment is deliberately rejected here: it
requires readiness reconciliation and grant rotation, not another bootstrap.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_workspaces.infrastructure.models import AgentWorkspaceRuntime
from flowweave.modules.response_spaces.application.batch_configuration import (
    resolve_batch_configuration,
)
from flowweave.modules.response_spaces.application.directories import ensure_directory
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseTriageBatch,
    ResponseTriageSession,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now, uid
from flowweave.shared.errors import DomainError


def dispatch_initial_batch(db: Session, batch_id: str) -> dict:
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
    # A worker can lose its task ACK after the native dispatch committed.
    # Do not bootstrap again or turn an already accepted delivery into failure.
    if batch.state in {"RUNNING", "SUCCEEDED"}:
        return {"accepted": True, "batch_id": batch.id, "already_dispatched": True}
    space = read_space(db, batch.space_id, lock=True)
    if space.status != "ACTIVE":
        raise DomainError("RESPONSE_SPACE_PAUSED", "响应空间未启用", 409)
    if batch.state not in {"PENDING", "DISPATCHING"}:
        raise DomainError("RESPONSE_BATCH_DISPATCH_STATE", "批次不能重复派发", 409)
    segment = db.scalar(
        select(ResponseTriageSession)
        .where(
            ResponseTriageSession.owner_user_id == owner,
            ResponseTriageSession.space_id == batch.space_id,
            ResponseTriageSession.id == batch.triage_session_id,
        )
        .with_for_update()
    )
    if segment is None or segment.state not in {"WAITING", "ACTIVE"}:
        raise DomainError("RESPONSE_TRIAGE_SEGMENT_INVALID", "分诊会话段不可用", 409)
    if segment.binding_id and batch.state == "PENDING":
        raise DomainError("RESPONSE_TRIAGE_CONTINUATION_REQUIRED", "既有分诊会话需走续批流程", 409)
    config = resolve_batch_configuration(db, batch)
    directory = ensure_directory(db, batch.space_id, segment.id, kind="triage")
    runtime = db.scalar(
        select(AgentWorkspaceRuntime).where(
            AgentWorkspaceRuntime.workspace_id == directory["workspace_id"]
        )
    )
    if runtime is None or runtime.status != "ACTIVE":
        db.commit()  # Retain provisioning intent; no native conversation has been created.
        raise DomainError("RESPONSE_RUNTIME_NOT_READY", "响应运行环境正在准备", 409)
    if segment.binding_id is None:
        segment.binding_id = uid()
    if batch.state == "PENDING":
        batch.fencing_generation += 1
    batch.state = "DISPATCHING"
    segment.state = "ACTIVE"
    segment.started_at = segment.started_at or now()
    binding_id, workspace_id = segment.binding_id, directory["workspace_id"]
    # Persist the exact identities before network I/O. Bootstrap owns its own
    # durable CREATE command and ambiguous-message reconciliation.
    db.commit()
    result = conversations.bootstrap_conversation(
        db,
        workspace_id,
        work_directory_id=directory["work_directory_id"],
        conversation_id=binding_id,
        model_provider_id=config["model_provider_id"],
        model_name=config["model_name"],
        reasoning_effort=config.get("reasoning_effort"),
        content=(
            f"处理分诊批次 {batch_id}。"
            "先通过 read_response_context 获取 assignment 和 batch，再逐页读取 issues。"
            "创建新问题前必须检查本空间已有问题；同服务同类故障的重复、影响扩大或重启后复发，"
            "应读取候选问题的 evidence 并使用 LINK_ISSUE，只有独立根因才 CREATE_ISSUE。"
            "重复但无实质变化时 requires_attention=false，影响扩大或新事实时为 true。"
            "逐页读取本轮事件，为每条事件调用 decide_response_event，"
            "全部完成后调用 complete_response_batch；不要只用文本报告完成。"
        ),
        capability_version_ids=tuple(config["capability_version_ids"]),
        credential_ids=tuple(config["credential_ids"]),
        idempotency_key=f"response-triage-bootstrap:{batch_id}",
        system_message_suffix_append=config.get("instructions", ""),
        response_triage_batch_id=batch_id,
        interactive=False,
    )
    # The Agent can complete business work before bootstrap returns. Never
    # overwrite SUCCEEDED with RUNNING using an earlier ORM snapshot.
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
