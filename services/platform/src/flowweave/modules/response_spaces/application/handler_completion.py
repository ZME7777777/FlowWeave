"""Record a processing result only after its frozen evidence was delivered."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application import handler_authorization
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssue, ResponseIssueWork
from flowweave.modules.tasks.application.service import enqueue
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError


def complete_work(db: Session, token: str) -> dict:
    grant = handler_authorization.authenticate(db, token, write=True)
    work = db.scalar(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == grant.owner_user_id,
            ResponseIssueWork.space_id == grant.space_id,
            ResponseIssueWork.id == grant.work_id,
        )
        .with_for_update()
    )
    if work is None or work.state not in {"DISPATCHING", "RUNNING"}:
        raise handler_authorization.denied()
    upper = work.target_evidence_version
    if type(upper) is not int or upper < 1 or work.delivered_evidence_version < upper:
        raise DomainError("RESPONSE_WORK_EVIDENCE_INCOMPLETE", "请先读取本轮全部证据", 409)
    item = db.scalar(
        select(ResponseIssue)
        .where(
            ResponseIssue.owner_user_id == grant.owner_user_id,
            ResponseIssue.space_id == grant.space_id,
            ResponseIssue.id == work.issue_id,
        )
        .with_for_update()
    )
    if item is None or item.primary_binding_id != grant.binding_id:
        raise handler_authorization.denied()
    if work.target_attention_version > item.attention_version:
        raise DomainError("RESPONSE_WORK_TARGET_INVALID", "任务关注范围无效", 409)
    item.reviewed_attention_version = max(
        item.reviewed_attention_version, work.target_attention_version
    )
    item.row_version += 1
    # Completion concerns business evaluation, not native execution readiness.
    # Keep the task active until a formal native-state reconciliation closes it.
    work.evaluated_at = now()
    grant.revoked_at = work.evaluated_at
    enqueue(
        db,
        task_type="POLL_RESPONSE_HANDLER",
        aggregate_type="RESPONSE_ISSUE_WORK",
        aggregate_id=work.id,
        idempotency_key=f"response-handler-poll:{work.id}",
    )
    db.flush()
    return {
        "work_id": work.id,
        "reviewed_attention_version": item.reviewed_attention_version,
        "has_pending_updates": item.attention_version > item.reviewed_attention_version,
        "awaiting_native_completion": True,
    }
