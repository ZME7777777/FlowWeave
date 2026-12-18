"""Serial, cancellable lifecycle for an already-authorized terminal collector.

The caller owns the terminal lease, trusted destinations and persistent queues.
This loop does not allocate containers, copy credentials or acquire authority.
"""

import threading
from collections.abc import Callable, Sequence

from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    collect_terminal_cycle,
)


def supervise(
    execution_prefix: Sequence[str],
    destinations: tuple[SpaceDestination, ...],
    stop: threading.Event,
    *,
    report: Callable[[dict], None],
    timeout_seconds: int = 60,
    retry_seconds: float = 2,
    max_retry_seconds: float = 30,
) -> None:
    if not execution_prefix or not destinations:
        raise ValueError("An authorized source and destinations are required")
    if not 0 < retry_seconds <= max_retry_seconds <= 60:
        raise ValueError("Invalid collector retry bounds")
    if not 1 <= timeout_seconds <= 300:
        raise ValueError("Invalid collection duration")
    delay = retry_seconds
    while not stop.is_set():
        try:
            result = collect_terminal_cycle(
                execution_prefix, destinations, stop, timeout_seconds=timeout_seconds
            )
        except (OSError, RuntimeError):
            # Never report subprocess stderr, message bodies or credential data.
            report({"state": "FAILED", "code": "RESPONSE_COLLECTOR_CYCLE_FAILED"})
            if stop.wait(delay):
                return
            delay = min(max_retry_seconds, delay * 2)
            continue
        listener = result["listener"]
        if listener is None or stop.is_set():
            return
        healthy = listener.ready and listener.exit_code == 0
        report(
            {
                "state": "WAITING" if healthy else "FAILED",
                "code": listener.reason,
                "received": listener.received,
                "destinations": {
                    identifier: {"acknowledged": value.acknowledged, "pending": value.deferred}
                    for identifier, value in result["destinations"].items()
                },
            }
        )
        if healthy:
            delay = retry_seconds
            # Even a clean process may exit immediately; use a cancellable
            # minimum delay so repeated exits cannot create a restart storm.
            if listener.reason == "STOPPED":
                return
            if stop.wait(delay):
                return
            continue
        if stop.wait(delay):
            return
        delay = min(max_retry_seconds, delay * 2)
