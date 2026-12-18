"""Interpret formal native readiness without treating unknown data as stopped."""

from typing import Any, Literal

TriageDisposition = Literal["WAIT", "CONTINUE", "SEAL", "NEEDS_REVIEW"]


def disposition(readiness: dict[str, Any], *, batch_completed: bool) -> TriageDisposition:
    status = readiness.get("execution_status")
    if not isinstance(status, str):
        return "WAIT"
    status = status.lower()
    if status in {"running", "starting", "executing", "stopping"}:
        return "WAIT"
    if status == "finished":
        return "SEAL" if batch_completed else "NEEDS_REVIEW"
    if status in {"error", "stuck"}:
        return "NEEDS_REVIEW"
    # PAUSED may be a deliberate human action; never auto-resume it.
    if status in {"paused", "waiting_for_user_input", "waiting_for_confirmation"}:
        return "WAIT"
    if status == "idle" and readiness.get("ready") is True:
        return "CONTINUE" if batch_completed else "NEEDS_REVIEW"
    return "WAIT"
