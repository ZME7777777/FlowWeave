"""Issue-bound context reads for native processing tools."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application import handler_authorization, issue_work, issues
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseIssueEvent,
    ResponseIssueWork,
)
from flowweave.shared.errors import DomainError


def read_context(
    db: Session,
    token: str,
    *,
    resource: str,
    after_version: int = 0,
    limit: int = 30,
    event_id: str | None = None,
) -> dict:
    if (
        type(after_version) is not int
        or after_version < 0
        or type(limit) is not int
        or not 1 <= limit <= 100
    ):
        raise DomainError("RESPONSE_HANDLER_ARGUMENTS_INVALID", "读取参数无效", 422)
    grant = handler_authorization.authenticate(db, token, write=resource == "evidence")
    query = select(ResponseIssueWork).where(
        ResponseIssueWork.owner_user_id == grant.owner_user_id,
        ResponseIssueWork.space_id == grant.space_id,
        ResponseIssueWork.id == grant.work_id,
    )
    work = db.scalar(query.with_for_update() if resource == "evidence" else query)
    if work is None:
        raise handler_authorization.denied()
    if resource == "assignment":
        return issue_work.read_work(db, grant.space_id, work.issue_id, work.id)
    if resource == "issue":
        return issues.project(issues.issue(db, grant.space_id, work.issue_id))
    if resource == "evidence":
        from flowweave.modules.response_spaces.application.evidence_coverage import (
            contiguous_coverage,
        )

        result = issue_work.work_evidence(
            db, grant.space_id, work.issue_id, work.id, after_version=after_version, limit=limit
        )
        # Only actual returned rows can advance delivery coverage. A skipped
        # page or a caller-supplied cursor is never evidence of delivery.
        ranges = [(entry["version"], entry["version"]) for entry in result["items"]]
        work.delivered_evidence_version = contiguous_coverage(
            current_version=work.delivered_evidence_version,
            target_version=work.target_evidence_version,
            delivered_ranges=ranges,
        )
        db.flush()
        result["delivered_through_version"] = work.delivered_evidence_version
        return result
    if resource == "original_event" and event_id:
        linked = db.scalar(
            select(ResponseIssueEvent.id)
            .where(
                ResponseIssueEvent.owner_user_id == grant.owner_user_id,
                ResponseIssueEvent.space_id == grant.space_id,
                ResponseIssueEvent.issue_id == work.issue_id,
                ResponseIssueEvent.event_id == event_id,
                ResponseIssueEvent.is_current.is_(True),
            )
            .limit(1)
        )
        if linked is None:
            raise DomainError("RESPONSE_HANDLER_EVENT_DENIED", "事件不属于当前处理问题", 403)
        return issues.original_event(db, grant.space_id, event_id)
    raise DomainError("RESPONSE_HANDLER_RESOURCE_INVALID", "读取资源无效", 422)
