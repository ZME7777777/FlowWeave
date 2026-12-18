"""Issue projections and version-checked evidence append operations."""

from copy import deepcopy
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import (
    ResponseEvent,
    ResponseIssue,
    ResponseIssueEvent,
    ResponseIssueEvidence,
)
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.database import now, uid
from flowweave.shared.errors import DomainError


def issue(db: Session, space_id: str, issue_id: str, *, lock: bool = False) -> ResponseIssue:
    read_space(db, space_id)
    query = select(ResponseIssue).where(
        ResponseIssue.owner_user_id == current_user_id(),
        ResponseIssue.space_id == space_id,
        ResponseIssue.id == issue_id,
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise DomainError("RESPONSE_ISSUE_NOT_FOUND", "问题不存在", 404)
    return item


def project(item: ResponseIssue) -> dict[str, Any]:
    return {
        key: getattr(item, key)
        for key in (
            "id",
            "space_id",
            "issue_number",
            "title",
            "service_key",
            "status",
            "severity",
            "evidence_version",
            "attention_version",
            "reviewed_attention_version",
            "primary_binding_id",
            "row_version",
            "created_at",
            "updated_at",
        )
    }


def list_issues(db: Session, space_id: str, after_number: int, limit: int) -> dict[str, Any]:
    read_space(db, space_id)
    items = db.scalars(
        select(ResponseIssue)
        .where(
            ResponseIssue.owner_user_id == current_user_id(),
            ResponseIssue.space_id == space_id,
            ResponseIssue.issue_number > after_number,
        )
        .order_by(ResponseIssue.issue_number)
        .limit(limit + 1)
    ).all()
    return {
        "items": [project(item) for item in items[:limit]],
        "next_after_number": items[limit - 1].issue_number if len(items) > limit else None,
    }


def create_issue(db: Session, space_id: str, title: str, service_key: str | None) -> dict[str, Any]:
    space = read_space(db, space_id, lock=True)
    title = title.strip()
    if not title:
        raise DomainError("RESPONSE_ISSUE_TITLE_REQUIRED", "问题标题不能为空", 422)
    number = (
        db.scalar(
            select(func.max(ResponseIssue.issue_number)).where(
                ResponseIssue.owner_user_id == current_user_id(),
                ResponseIssue.space_id == space_id,
            )
        )
        or 0
    )
    item = ResponseIssue(
        id=uid(),
        owner_user_id=current_user_id(),
        space_id=space_id,
        issue_number=number + 1,
        title=title,
        service_key=service_key,
        handler_configuration_version=space.handler_configuration_version,
        handler_configuration_snapshot_json=deepcopy(space.handler_configuration_json),
    )
    db.add(item)
    db.flush()
    return project(item)


def append_evidence(
    db: Session,
    space_id: str,
    issue_id: str,
    *,
    expected_row_version: int,
    source_event_id: str,
    requires_attention: bool,
) -> dict[str, Any]:
    item = issue(db, space_id, issue_id, lock=True)
    if item.row_version != expected_row_version:
        raise DomainError("VERSION_CONFLICT", "问题已更新，请重新读取", 409)
    event = db.scalar(
        select(ResponseEvent).where(
            ResponseEvent.owner_user_id == current_user_id(),
            ResponseEvent.space_id == space_id,
            ResponseEvent.id == source_event_id,
        )
    )
    if event is None:
        raise DomainError("RESPONSE_EVENT_NOT_FOUND", "事件不存在", 404)
    existing = db.scalar(
        select(ResponseIssueEvidence).where(
            ResponseIssueEvidence.owner_user_id == current_user_id(),
            ResponseIssueEvidence.space_id == space_id,
            ResponseIssueEvidence.issue_id == issue_id,
            ResponseIssueEvidence.source_event_id == event.id,
        )
    )
    if existing is not None:
        return {"evidence_id": existing.id, "version": existing.version, "issue": project(item)}
    item.evidence_version += 1
    if requires_attention:
        item.attention_version += 1
    entry = ResponseIssueEvidence(
        id=uid(),
        owner_user_id=current_user_id(),
        space_id=space_id,
        issue_id=issue_id,
        version=item.evidence_version,
        change_kind="INITIAL" if item.evidence_version == 1 else "NEW_EVIDENCE",
        title=event.normalized_content[:300] or "新事件",
        source_event_id=event.id,
        requires_attention=requires_attention,
        attention_version=item.attention_version if requires_attention else None,
        detail_json={"trigger_id": event.trigger_id},
    )
    db.add(entry)
    db.add(
        ResponseIssueEvent(
            id=uid(),
            owner_user_id=current_user_id(),
            space_id=space_id,
            issue_id=issue_id,
            event_id=event.id,
            relation_version=1,
        )
    )
    item.row_version += 1
    item.last_seen_at = now()
    db.flush()
    return {"evidence_id": entry.id, "version": entry.version, "issue": project(item)}


def evidence(
    db: Session, space_id: str, issue_id: str, after_version: int, limit: int
) -> dict[str, Any]:
    item = issue(db, space_id, issue_id)
    entries = db.scalars(
        select(ResponseIssueEvidence)
        .where(
            ResponseIssueEvidence.owner_user_id == current_user_id(),
            ResponseIssueEvidence.space_id == space_id,
            ResponseIssueEvidence.issue_id == issue_id,
            ResponseIssueEvidence.version > after_version,
        )
        .order_by(ResponseIssueEvidence.version)
        .limit(limit + 1)
    ).all()
    return {
        "issue": project(item),
        "items": [
            {
                key: getattr(entry, key)
                for key in (
                    "id",
                    "version",
                    "change_kind",
                    "title",
                    "source_event_id",
                    "requires_attention",
                    "attention_version",
                    "detail_json",
                    "created_at",
                )
            }
            for entry in entries[:limit]
        ],
        "next_after_version": entries[limit - 1].version if len(entries) > limit else None,
    }


def original_event(db: Session, space_id: str, event_id: str) -> dict[str, Any]:
    import hashlib
    import json

    read_space(db, space_id)
    event = db.scalar(
        select(ResponseEvent).where(
            ResponseEvent.owner_user_id == current_user_id(),
            ResponseEvent.space_id == space_id,
            ResponseEvent.id == event_id,
        )
    )
    if event is None:
        raise DomainError("RESPONSE_EVENT_NOT_FOUND", "事件不存在", 404)
    prefix = f"response-spaces/{current_user_id()}/{space_id}/events/{event.id}/"
    if not event.original_payload_ref.startswith(prefix):
        raise DomainError("RESPONSE_EVENT_STORAGE_INVALID", "原始事件引用无效", 409)
    raw = get_artifact_store().read(event.original_payload_ref)
    if hashlib.sha256(raw).hexdigest() != event.payload_sha256:
        raise DomainError("RESPONSE_EVENT_DIGEST_MISMATCH", "原始事件校验失败", 409)
    return {
        "id": event.id,
        "trigger_id": event.trigger_id,
        "received_at": event.received_at,
        "original_payload": json.loads(raw),
    }


def linked_events(
    db: Session, space_id: str, issue_id: str, *, offset: int, limit: int
) -> dict[str, Any]:
    """List actual current event links; evidence revisions are a separate view."""
    issue(db, space_id, issue_id)
    owner = current_user_id()
    query = (
        select(ResponseEvent)
        .join(
            ResponseIssueEvent,
            (ResponseIssueEvent.owner_user_id == ResponseEvent.owner_user_id)
            & (ResponseIssueEvent.space_id == ResponseEvent.space_id)
            & (ResponseIssueEvent.event_id == ResponseEvent.id),
        )
        .where(
            ResponseIssueEvent.owner_user_id == owner,
            ResponseIssueEvent.space_id == space_id,
            ResponseIssueEvent.issue_id == issue_id,
            ResponseIssueEvent.is_current.is_(True),
        )
        .distinct()
        .order_by(ResponseEvent.received_at.desc(), ResponseEvent.id.desc())
        .offset(offset)
        .limit(limit + 1)
    )
    rows = db.scalars(query).all()
    total = db.scalar(
        select(func.count(func.distinct(ResponseIssueEvent.event_id))).where(
            ResponseIssueEvent.owner_user_id == owner,
            ResponseIssueEvent.space_id == space_id,
            ResponseIssueEvent.issue_id == issue_id,
            ResponseIssueEvent.is_current.is_(True),
        )
    )
    return {
        "total": int(total or 0),
        "items": [
            {
                "id": event.id,
                "trigger_id": event.trigger_id,
                "source_message_id": event.source_message_id,
                "content": event.normalized_content,
                "occurred_at": event.occurred_at,
                "received_at": event.received_at,
                "triage_state": event.triage_state,
                "triage_decision": event.triage_decision_json,
            }
            for event in rows[:limit]
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }
