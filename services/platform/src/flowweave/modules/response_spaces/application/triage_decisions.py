"""Transactional decisions for the exact events held by a native triage grant."""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application import issues, tool_authorization
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseTriageBatch,
    ResponseTriageBatchEvent,
)
from flowweave.modules.tasks.application.service import enqueue
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError


def decide(
    db: Session,
    token: str,
    *,
    event_id: str,
    action: Literal["IGNORE", "CREATE_ISSUE", "LINK_ISSUE"],
    reason: str,
    issue_id: str | None = None,
    title: str | None = None,
    requires_attention: bool = True,
) -> dict:
    grant = tool_authorization.authenticate(db, token, write=True)
    batch = db.scalar(
        select(ResponseTriageBatch)
        .where(
            ResponseTriageBatch.owner_user_id == grant.owner_user_id,
            ResponseTriageBatch.space_id == grant.space_id,
            ResponseTriageBatch.id == grant.batch_id,
        )
        .with_for_update()
    )
    member = db.scalar(
        select(ResponseTriageBatchEvent)
        .where(
            ResponseTriageBatchEvent.owner_user_id == grant.owner_user_id,
            ResponseTriageBatchEvent.space_id == grant.space_id,
            ResponseTriageBatchEvent.batch_id == grant.batch_id,
            ResponseTriageBatchEvent.event_id == event_id,
        )
        .with_for_update()
    )
    if batch is None or member is None:
        raise DomainError("RESPONSE_EVENT_OUTSIDE_BATCH", "事件不属于当前分诊批次", 403)
    event = db.scalar(
        select(ResponseEvent)
        .where(
            ResponseEvent.owner_user_id == grant.owner_user_id,
            ResponseEvent.space_id == grant.space_id,
            ResponseEvent.id == event_id,
        )
        .with_for_update()
    )
    if event is None:
        raise DomainError("RESPONSE_EVENT_NOT_FOUND", "事件不存在", 404)
    if member.decision_state == "DECIDED":
        return {"decision": event.triage_decision_json, "duplicate": True}
    if not reason.strip():
        raise DomainError("RESPONSE_DECISION_REASON_REQUIRED", "分诊原因不能为空", 422)
    if action == "CREATE_ISSUE":
        if not title or not title.strip() or issue_id:
            raise DomainError("RESPONSE_DECISION_INVALID", "新建问题需提供标题", 422)
        created = issues.create_issue(db, grant.space_id, title, None)
        issue_id = created["id"]
    if action in {"CREATE_ISSUE", "LINK_ISSUE"}:
        if not issue_id:
            raise DomainError("RESPONSE_DECISION_INVALID", "请选择关联问题", 422)
        item = issues.issue(db, grant.space_id, issue_id, lock=True)
        issues.append_evidence(
            db,
            grant.space_id,
            issue_id,
            expected_row_version=item.row_version,
            source_event_id=event_id,
            requires_attention=True if action == "CREATE_ISSUE" else requires_attention,
        )
    elif action != "IGNORE" or issue_id or title:
        raise DomainError("RESPONSE_DECISION_INVALID", "分诊动作无效", 422)
    event.triage_decision_json = {
        "action": action,
        "reason": reason,
        "issue_id": issue_id,
        "batch_id": batch.id,
        "binding_id": grant.binding_id,
        "requires_attention": (True if action == "CREATE_ISSUE" else requires_attention)
        if action != "IGNORE"
        else False,
    }
    event.triage_state = "DECIDED"
    member.decision_state, member.decision_ref = "DECIDED", issue_id
    db.flush()
    return {"decision": event.triage_decision_json, "duplicate": False}


def complete(db: Session, token: str) -> dict:
    grant = tool_authorization.authenticate(db, token, write=True)
    batch = db.scalar(
        select(ResponseTriageBatch)
        .where(
            ResponseTriageBatch.owner_user_id == grant.owner_user_id,
            ResponseTriageBatch.space_id == grant.space_id,
            ResponseTriageBatch.id == grant.batch_id,
        )
        .with_for_update()
    )
    outstanding = db.scalar(
        select(ResponseTriageBatchEvent.id)
        .where(
            ResponseTriageBatchEvent.owner_user_id == grant.owner_user_id,
            ResponseTriageBatchEvent.space_id == grant.space_id,
            ResponseTriageBatchEvent.batch_id == grant.batch_id,
            ResponseTriageBatchEvent.decision_state != "DECIDED",
        )
        .limit(1)
    )
    if batch is None or outstanding:
        raise DomainError("RESPONSE_BATCH_INCOMPLETE", "批次仍有未分诊事件", 409)
    # Persist business completion only; OpenHands still owns execution readiness.
    batch.state = "SUCCEEDED"
    grant.revoked_at = now()
    enqueue(
        db,
        task_type="POLL_RESPONSE_TRIAGE",
        aggregate_type="RESPONSE_TRIAGE_BATCH",
        aggregate_id=batch.id,
        idempotency_key=f"response-triage-poll:{batch.id}",
    )
    db.flush()
    return {"batch_id": batch.id, "completed": True}
