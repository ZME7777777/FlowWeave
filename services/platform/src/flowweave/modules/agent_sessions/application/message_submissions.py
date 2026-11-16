"""Short DB cancellation/delivery fences; OpenHands still owns delivered events and pause.

A submission moves PREPARING -> DISPATCHING -> DELIVERED | FAILED | AMBIGUOUS.
The outcome is written by the API worker that performed the native append,
even after the browser request was aborted, so a reloaded browser can claim the
formal OpenHands user event instead of guessing from the event window.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.infrastructure.models import AgentMessageSubmission
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

logger = logging.getLogger(__name__)


def _query(binding_id: str, submission_id: str):
    return select(AgentMessageSubmission).where(
        AgentMessageSubmission.owner_user_id == current_user_id(),
        AgentMessageSubmission.binding_id == binding_id,
        AgentMessageSubmission.submission_id == submission_id,
    )


def _insert(db: Session, binding_id: str, submission_id: str, phase: str) -> bool:
    if not submission_id or len(submission_id) > 200:
        raise DomainError("AGENT_SUBMISSION_ID_INVALID", "消息提交标识无效", 422)
    return (
        db.execute(
            insert(AgentMessageSubmission)
            .values(
                id=str(uuid4()),
                owner_user_id=current_user_id(),
                binding_id=binding_id,
                submission_id=submission_id,
                phase=phase,
                pause_requested=phase == "CANCELLED",
                created_at=now(),
            )
            .on_conflict_do_nothing(index_elements=["owner_user_id", "binding_id", "submission_id"])
            .returning(AgentMessageSubmission.id)
        ).scalar_one_or_none()
        is not None
    )


def _projection(item: AgentMessageSubmission) -> dict[str, str | None]:
    return {"submission_id": item.submission_id, "phase": item.phase, "event_id": item.event_id}


def begin(db: Session, binding_id: str, submission_id: str) -> None:
    if _insert(db, binding_id, submission_id, "PREPARING"):
        return
    # Only a definite pre-append rejection may reuse its submission identity.
    retried = db.execute(
        update(AgentMessageSubmission)
        .where(
            AgentMessageSubmission.owner_user_id == current_user_id(),
            AgentMessageSubmission.binding_id == binding_id,
            AgentMessageSubmission.submission_id == submission_id,
            AgentMessageSubmission.phase == "FAILED",
        )
        .values(phase="PREPARING", event_id=None, pause_requested=False)
        .returning(AgentMessageSubmission.id)
    ).scalar_one_or_none()
    if retried:
        return
    item = db.scalar(_query(binding_id, submission_id))
    if item is not None and item.phase == "CANCELLED":
        raise DomainError("AGENT_MESSAGE_CANCELLED", "已取消发送，消息已回到发送框", 409)
    raise DomainError(
        "AGENT_MESSAGE_SUBMISSION_EXISTS",
        "此消息已提交，请勿重复发送",
        409,
        _projection(item) if item is not None else {},
    )


def status(db: Session, binding_id: str, submission_id: str) -> dict[str, str | None]:
    item = db.scalar(_query(binding_id, submission_id))
    if item is None:
        raise DomainError("AGENT_MESSAGE_SUBMISSION_NOT_FOUND", "未找到此消息提交记录", 404)
    return _projection(item)


def cancel(db: Session, binding_id: str, submission_id: str) -> dict[str, bool]:
    # A tombstone also wins when cancellation reaches another API worker first.
    _insert(db, binding_id, submission_id, "CANCELLED")
    item = db.scalar(_query(binding_id, submission_id).with_for_update())
    assert item is not None
    if item.phase == "PREPARING":
        item.phase = "CANCELLED"
    item.pause_requested = True
    db.flush()
    return {"cancelled": item.phase == "CANCELLED"}


def discard_preparation(db: Session, binding_id: str, submission_id: str) -> None:
    # Called only after a completed worker error, never coroutine cancellation.
    db.execute(
        delete(AgentMessageSubmission).where(
            AgentMessageSubmission.owner_user_id == current_user_id(),
            AgentMessageSubmission.binding_id == binding_id,
            AgentMessageSubmission.submission_id == submission_id,
            AgentMessageSubmission.phase == "PREPARING",
        )
    )


@dataclass
class DispatchFence:
    sessions: Callable[[], Session]
    binding_id: str
    submission_id: str

    def claim(self) -> None:
        with self.sessions() as db:
            changed = db.execute(
                update(AgentMessageSubmission)
                .where(
                    AgentMessageSubmission.owner_user_id == current_user_id(),
                    AgentMessageSubmission.binding_id == self.binding_id,
                    AgentMessageSubmission.submission_id == self.submission_id,
                    AgentMessageSubmission.phase == "PREPARING",
                )
                .values(phase="DISPATCHING")
                .returning(AgentMessageSubmission.id)
            ).scalar_one_or_none()
            db.commit()
        if not changed:
            raise DomainError("AGENT_MESSAGE_CANCELLED", "已取消发送，消息已回到发送框", 409)

    def settle(self, phase: str, event_id: str | None = None) -> None:
        with self.sessions() as db:
            db.execute(
                update(AgentMessageSubmission)
                .where(
                    AgentMessageSubmission.owner_user_id == current_user_id(),
                    AgentMessageSubmission.binding_id == self.binding_id,
                    AgentMessageSubmission.submission_id == self.submission_id,
                    AgentMessageSubmission.phase == "DISPATCHING",
                )
                .values(phase=phase, event_id=event_id)
            )
            db.commit()

    def pause_requested(self) -> bool:
        with self.sessions() as db:
            item = db.scalar(_query(self.binding_id, self.submission_id))
            return bool(item and item.pause_requested)


_fence: ContextVar[DispatchFence | None] = ContextVar("message_submission_fence", default=None)


@contextmanager
def fenced(fence: DispatchFence | None) -> Iterator[None]:
    token = _fence.set(fence)
    try:
        yield
    finally:
        _fence.reset(token)


def failed_before_native_append(error: DomainError) -> bool:
    return (
        error.code == "RUNTIME_MESSAGE_NOT_SUBMITTED"
        and error.details.get("native_append_started") is False
    )


def _failure_phase(error: BaseException) -> tuple[str, str | None]:
    if not isinstance(error, DomainError):
        return "AMBIGUOUS", None
    details = error.details if isinstance(error.details, dict) else {}
    cursor = details.get("cursor")
    if details.get("event_persisted") is True and isinstance(cursor, str) and cursor:
        return "DELIVERED", cursor
    if failed_before_native_append(error) or (
        error.status < 500 and details.get("outcome_unknown") is not True
    ):
        return "FAILED", None
    return "AMBIGUOUS", None


def _settle(fence: DispatchFence, phase: str, event_id: str | None = None) -> None:
    try:
        fence.settle(phase, event_id)
    except Exception:  # noqa: BLE001 - the native outcome must still reach the caller.
        logger.warning("message_submission_settle_failed phase=%s", phase, exc_info=True)


def dispatch(runtime, handle, content: str, image_urls=()):
    fence = _fence.get()
    if fence is not None:
        fence.claim()
    try:
        result = runtime.send_message(handle, content, image_urls)
    except BaseException as exc:
        if fence is not None:
            _settle(fence, *_failure_phase(exc))
        raise
    else:
        if fence is not None:
            _settle(fence, "DELIVERED", getattr(result, "cursor", None) or None)
        return result
    finally:
        # A native append is irreversible. If cancel lost the atomic fence,
        # repeat the formal interrupt after append, even if the browser left.
        if fence is not None and fence.pause_requested():
            runtime.interrupt(handle)
