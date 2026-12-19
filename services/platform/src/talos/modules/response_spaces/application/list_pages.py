"""Bounded, tenant-scoped UI list queries; searches precede pagination."""

from sqlalchemy import String, cast, func, or_, select

from talos.modules.response_spaces.application.spaces import read_space
from talos.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseIssue,
    ResponseIssueEvent,
    ResponseIssueEvidence,
    ResponseSpace,
    ResponseTriageBatch,
    ResponseTriageBatchEvent,
    ResponseTriageSession,
    ResponseTrigger,
)
from talos.modules.users.application.security import current_user_id
from talos.shared.errors import DomainError


def list_page(
    db, resource, *, space_id=None, issue_id=None, query="", status="", offset=0, limit=20
):
    models = {
        "spaces": ResponseSpace,
        "triggers": ResponseTrigger,
        "issues": ResponseIssue,
        "events": ResponseEvent,
        "triage": ResponseTriageSession,
        "evidence": ResponseIssueEvidence,
        "linked-events": ResponseEvent,
    }
    model = models.get(resource)
    if model is None or offset < 0 or not 1 <= limit <= 100 or len(query) > 200:
        raise DomainError("RESPONSE_LIST_QUERY_INVALID", "列表查询参数无效", 422)
    if resource != "spaces":
        read_space(db, space_id)
    statement = select(model).where(model.owner_user_id == current_user_id())
    if resource != "spaces":
        statement = statement.where(model.space_id == space_id)
    if resource in ("evidence", "linked-events"):
        from talos.modules.response_spaces.application.issues import issue

        issue(db, space_id, issue_id)
        if resource == "evidence":
            statement = statement.where(model.issue_id == issue_id)
        else:
            statement = statement.join(
                ResponseIssueEvent,
                (ResponseIssueEvent.owner_user_id == model.owner_user_id)
                & (ResponseIssueEvent.space_id == model.space_id)
                & (ResponseIssueEvent.event_id == model.id),
            ).where(ResponseIssueEvent.issue_id == issue_id)
    fields = {
        "spaces": ["name"],
        "triggers": ["name", "feishu_chat_id", "message_pattern"],
        "issues": ["id", "title", "service_key", "status", "issue_number"],
        "events": ["id", "normalized_content", "source_message_id"],
        "linked-events": ["id", "normalized_content", "source_message_id"],
        "triage": ["id", "business_date", "segment_no", "state"],
        "evidence": ["title", "change_kind", "version"],
    }[resource]
    if query.strip():
        statement = statement.where(
            or_(
                *[
                    cast(getattr(model, field), String).icontains(query.strip(), autoescape=True)
                    for field in fields
                ]
            )
        )
    if status and resource == "issues":
        statement = statement.where(model.status == status)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    order = model.created_at if hasattr(model, "created_at") else model.id
    rows = db.scalars(
        statement.order_by(order.desc(), model.id.desc()).offset(offset).limit(limit)
    ).all()
    allowed = {
        "spaces": ["id", "name", "status", "row_version"],
        "triggers": [
            "id",
            "name",
            "feishu_chat_id",
            "message_pattern",
            "enabled",
            "bot_webhook_secret_ref",
        ],
        "issues": [
            "id",
            "issue_number",
            "title",
            "service_key",
            "status",
            "severity",
            "evidence_version",
            "primary_binding_id",
        ],
        "events": [
            "id",
            "trigger_id",
            "normalized_content",
            "source_message_id",
            "received_at",
            "triage_state",
        ],
        "linked-events": [
            "id",
            "trigger_id",
            "normalized_content",
            "source_message_id",
            "received_at",
            "triage_state",
        ],
        "triage": ["id", "business_date", "segment_no", "state", "binding_id"],
        "evidence": [
            "id",
            "version",
            "title",
            "change_kind",
            "source_event_id",
            "detail_json",
            "created_at",
        ],
    }[resource]
    items = [{key: getattr(row, key) for key in allowed} for row in rows]
    if resource in ("events", "linked-events"):
        names = dict(
            db.execute(
                select(ResponseTrigger.id, ResponseTrigger.name).where(
                    ResponseTrigger.owner_user_id == current_user_id(),
                    ResponseTrigger.space_id == space_id,
                )
            ).all()
        )
        for item in items:
            item["content"] = item.pop("normalized_content")
            item["trigger_name"] = names.get(item["trigger_id"], "")
    if resource == "issues" and rows:
        counts = dict(
            db.execute(
                select(ResponseIssueEvent.issue_id, func.count())
                .where(
                    ResponseIssueEvent.owner_user_id == current_user_id(),
                    ResponseIssueEvent.space_id == space_id,
                    ResponseIssueEvent.issue_id.in_([row.id for row in rows]),
                )
                .group_by(ResponseIssueEvent.issue_id)
            ).all()
        )
        for item in items:
            item["event_count"] = counts.get(item["id"], 0)
    if resource == "triage" and rows:
        counts = db.execute(
            select(
                ResponseTriageBatch.triage_session_id,
                func.count(func.distinct(ResponseTriageBatch.id)),
                func.count(ResponseTriageBatchEvent.id),
                func.count(func.distinct(ResponseTriageBatchEvent.decision_ref)),
            )
            .outerjoin(
                ResponseTriageBatchEvent,
                (ResponseTriageBatchEvent.owner_user_id == ResponseTriageBatch.owner_user_id)
                & (ResponseTriageBatchEvent.space_id == ResponseTriageBatch.space_id)
                & (ResponseTriageBatchEvent.batch_id == ResponseTriageBatch.id),
            )
            .where(
                ResponseTriageBatch.owner_user_id == current_user_id(),
                ResponseTriageBatch.space_id == space_id,
                ResponseTriageBatch.triage_session_id.in_([row.id for row in rows]),
            )
            .group_by(ResponseTriageBatch.triage_session_id)
        ).all()
        by_id = {
            identifier: (batches, events, issues) for identifier, batches, events, issues in counts
        }
        for item in items:
            batches, events, issues = by_id.get(item["id"], (0, 0, 0))
            item.update(batch_count=batches, event_count=events, issue_count=issues)
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < total else None,
    }
