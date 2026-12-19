"""Drain the collector outbox only after an explicit platform acknowledgement."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


@dataclass(frozen=True)
class DeliveryResult:
    acknowledged: int
    deferred: bool


def drain(
    spool: CliSpool, deliver: Callable[[dict[str, Any]], dict[str, Any]], *, limit: int = 50
) -> DeliveryResult:
    acknowledged = 0
    for item in spool.pending(limit):
        try:
            response = deliver(item["payload"])
        except Exception:
            # An unknown outcome is retried with the original message identity.
            return DeliveryResult(acknowledged, True)
        if not isinstance(response, dict):
            return DeliveryResult(acknowledged, True)
        accepted = (
            response.get("accepted") is True
            and isinstance(response.get("event_id"), str)
            and bool(response["event_id"].strip())
        )
        explicitly_skipped = (
            response.get("accepted") is False and response.get("reason") == "UNSUPPORTED_EVENT"
        )
        # NO_ENABLED_TRIGGER may be a temporary configuration condition: keep
        # the event rather than silently dropping it during reconfiguration.
        if not accepted and not explicitly_skipped:
            return DeliveryResult(acknowledged, True)
        spool.acknowledge([item["sequence"]])
        acknowledged += 1
    return DeliveryResult(acknowledged, False)
