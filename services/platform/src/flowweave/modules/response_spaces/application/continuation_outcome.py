"""Interpret the existing durable message ledger before any continuation retry."""

from typing import Any, Literal

from flowweave.shared.errors import DomainError

ContinuationAction = Literal["PREPARE", "RETRY_PREAPPEND", "ADOPT", "WAIT"]


def continuation_action(status: dict[str, Any] | None) -> ContinuationAction:
    if status is None:
        return "PREPARE"
    phase = status.get("phase")
    if phase == "FAILED":
        # The shared ledger uses FAILED only for definite pre-append rejection.
        return "RETRY_PREAPPEND"
    if phase == "DELIVERED":
        event_id = status.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            return "WAIT"
        return "ADOPT"
    if phase in {"PREPARING", "DISPATCHING", "AMBIGUOUS"}:
        return "WAIT"
    if phase == "CANCELLED":
        raise DomainError("RESPONSE_TRIAGE_SUBMISSION_CANCELLED", "分诊提交已取消，需显式恢复", 409)
    raise DomainError("RESPONSE_TRIAGE_SUBMISSION_INVALID", "分诊提交状态需要核对", 409)
