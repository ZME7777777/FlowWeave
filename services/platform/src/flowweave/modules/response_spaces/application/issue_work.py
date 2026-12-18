"""Prepare one processing intent per issue under the issue row lock."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.issues import issue
from flowweave.modules.response_spaces.application.spaces import read_space
from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueWork
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import uid

ACTIVE_STATES = ("PENDING", "DISPATCHING", "RUNNING", "UNKNOWN")


def prepare_issue_work(db: Session, space_id: str, issue_id: str) -> str | None:
    space = read_space(db, space_id, lock=True)
    item = issue(db, space_id, issue_id, lock=True)
    if space.status != "ACTIVE" or item.status not in {"OPEN", "INVESTIGATING", "OBSERVING"}:
        return None
    if item.attention_version <= item.reviewed_attention_version:
        return None
    existing = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.state.in_(ACTIVE_STATES),
        )
    )
    if existing is not None:
        # Keep the original assignment immutable; later evidence remains pending.
        return existing.id
    previous = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.target_attention_version == item.attention_version,
        )
    )
    if previous is not None:
        # A failed attempt requires explicit recovery, not an endless retry loop.
        return None
    work = ResponseIssueWork(
        id=uid(),
        owner_user_id=current_user_id(),
        space_id=space_id,
        issue_id=issue_id,
        target_attention_version=item.attention_version,
        target_evidence_version=item.evidence_version,
        binding_id=item.primary_binding_id,
        state="PENDING",
    )
    db.add(work)
    db.flush()
    return work.id


def read_work(db: Session, space_id: str, issue_id: str, work_id: str) -> dict:
    """Read a processing assignment without granting access by opaque ID alone."""
    from flowweave.shared.errors import DomainError

    item = issue(db, space_id, issue_id)
    work = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.id == work_id,
        )
    )
    if work is None:
        raise DomainError("RESPONSE_ISSUE_WORK_NOT_FOUND", "问题处理任务不存在", 404)
    return {
        "id": work.id,
        "space_id": work.space_id,
        "issue_id": work.issue_id,
        "state": work.state,
        "binding_id": work.binding_id,
        "target_attention_version": work.target_attention_version,
        "latest_attention_version": item.attention_version,
        "reviewed_attention_version": item.reviewed_attention_version,
        "has_newer_evidence": item.attention_version > work.target_attention_version,
        "last_error_code": work.last_error_code,
        "created_at": work.created_at,
        "updated_at": work.updated_at,
    }


def list_work(db: Session, space_id: str, issue_id: str, *, offset: int, limit: int) -> dict:
    """Bounded history projection; every row belongs to the authorized issue."""
    from flowweave.shared.errors import DomainError

    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise DomainError("RESPONSE_WORK_PAGE_INVALID", "处理记录分页参数无效", 422)
    item = issue(db, space_id, issue_id)
    rows = db.scalars(
        select(ResponseIssueWork)
        .where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
        )
        .order_by(ResponseIssueWork.created_at.desc(), ResponseIssueWork.id.desc())
        .offset(offset)
        .limit(limit + 1)
    ).all()
    return {
        "items": [
            {
                "id": work.id,
                "state": work.state,
                "binding_id": work.binding_id,
                "target_attention_version": work.target_attention_version,
                "has_newer_evidence": item.attention_version > work.target_attention_version,
                "last_error_code": work.last_error_code,
                "created_at": work.created_at,
                "updated_at": work.updated_at,
            }
            for work in rows[:limit]
        ],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def work_evidence(
    db: Session, space_id: str, issue_id: str, work_id: str, *, after_version: int, limit: int
) -> dict:
    """Read only evidence inside the assignment's immutable upper boundary."""
    from flowweave.modules.response_spaces.infrastructure.models import ResponseIssueEvidence
    from flowweave.shared.errors import DomainError

    if (
        type(after_version) is not int
        or after_version < 0
        or type(limit) is not int
        or not 1 <= limit <= 100
    ):
        raise DomainError("RESPONSE_WORK_PAGE_INVALID", "证据分页参数无效", 422)
    item = issue(db, space_id, issue_id)
    work = db.scalar(
        select(ResponseIssueWork).where(
            ResponseIssueWork.owner_user_id == current_user_id(),
            ResponseIssueWork.space_id == space_id,
            ResponseIssueWork.issue_id == issue_id,
            ResponseIssueWork.id == work_id,
        )
    )
    if work is None:
        raise DomainError("RESPONSE_ISSUE_WORK_NOT_FOUND", "问题处理任务不存在", 404)
    upper = work.target_evidence_version
    if type(upper) is not int or upper < 1:
        raise DomainError("RESPONSE_WORK_EVIDENCE_UNKNOWN", "任务证据边界未知，需显式恢复", 409)
    rows = db.scalars(
        select(ResponseIssueEvidence)
        .where(
            ResponseIssueEvidence.owner_user_id == current_user_id(),
            ResponseIssueEvidence.space_id == space_id,
            ResponseIssueEvidence.issue_id == issue_id,
            ResponseIssueEvidence.version > after_version,
            ResponseIssueEvidence.version <= upper,
        )
        .order_by(ResponseIssueEvidence.version)
        .limit(limit + 1)
    ).all()
    return {
        "work_id": work.id,
        "through_version": upper,
        "latest_evidence_version": item.evidence_version,
        "has_newer_evidence": item.evidence_version > upper,
        "items": [
            {
                key: getattr(row, key)
                for key in (
                    "id",
                    "version",
                    "change_kind",
                    "title",
                    "source_event_id",
                    "attention_version",
                    "detail_json",
                    "created_at",
                )
            }
            for row in rows[:limit]
        ],
        "next_after_version": rows[limit - 1].version if len(rows) > limit else None,
    }
