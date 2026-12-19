"""Serial, cancellable lifecycle for an already-authorized terminal collector.

The caller owns the terminal lease, trusted destinations and persistent queues.
This loop does not allocate containers, copy credentials or acquire authority.
"""

import threading
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Engine

from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    collect_terminal_cycle,
)
from flowweave.modules.response_spaces.infrastructure.cli_listener import (
    ConsumerShutdownUnconfirmed,
    ListenerResult,
)


def supervise(
    execution_prefix: Sequence[str],
    destinations: tuple[SpaceDestination, ...],
    stop: threading.Event,
    *,
    report: Callable[[dict[str, Any]], None],
    timeout_seconds: int = 60,
    retry_seconds: float = 2,
    max_retry_seconds: float = 30,
    configuration_current: Callable[[], bool] | None = None,
    listener: Callable[..., ListenerResult] | None = None,
) -> None:
    if not execution_prefix or not destinations:
        raise ValueError("An authorized source and destinations are required")
    if not 0 < retry_seconds <= max_retry_seconds <= 60:
        raise ValueError("Invalid collector retry bounds")
    if not 1 <= timeout_seconds <= 300:
        raise ValueError("Invalid collection duration")
    delay = retry_seconds
    while not stop.is_set():
        if configuration_current is not None and not configuration_current():
            report({"state": "WAITING", "code": "RESPONSE_COLLECTOR_CONFIGURATION_CHANGED"})
            return
        try:
            options: dict[str, Any] = {"timeout_seconds": timeout_seconds}
            if listener is not None:
                options["listener"] = listener
            result = collect_terminal_cycle(execution_prefix, destinations, stop, **options)
        except ConsumerShutdownUnconfirmed:
            report({"state": "FAILED", "code": "RESPONSE_COLLECTOR_SHUTDOWN_UNCONFIRMED"})
            # Do not retry a possibly live native subscriber. The owning
            # lifecycle must physically fence it before releasing its lease.
            raise
        except (OSError, RuntimeError):
            # Never report subprocess stderr, message bodies or credential data.
            report({"state": "FAILED", "code": "RESPONSE_COLLECTOR_CYCLE_FAILED"})
            if stop.wait(delay):
                return
            delay = min(max_retry_seconds, delay * 2)
            continue
        listener_result = result["listener"]
        if listener_result is None or stop.is_set():
            return
        healthy = listener_result.ready and listener_result.exit_code == 0
        report(
            {
                "state": "WAITING" if healthy else "FAILED",
                "code": listener_result.reason,
                "received": listener_result.received,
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
            if listener_result.reason == "STOPPED":
                return
            if stop.wait(delay):
                return
            continue
        if stop.wait(delay):
            return
        delay = min(max_retry_seconds, delay * 2)


def supervise_owned_subscription(
    engine: Engine,
    execution_prefix: Sequence[str],
    destinations: tuple[SpaceDestination, ...],
    stop: threading.Event,
    *,
    manager_scope: str,
    app_id: str,
    report: Callable[[dict[str, Any]], None],
    timeout_seconds: int = 60,
) -> bool:
    """Run serial collection only while holding the configured application's lock.

    This entry point does not grant container access. Its execution prefix and
    destination bindings must already have passed the caller's ownership checks.
    The synchronous supervisor joins/stops its consumer before lock release.
    """
    from flowweave.modules.response_spaces.infrastructure.collector_lease import (
        subscription_lease,
    )

    if stop.is_set():
        return False
    with subscription_lease(engine, manager_scope=manager_scope, app_id=app_id) as acquired:
        if not acquired:
            report({"state": "WAITING", "code": "RESPONSE_SUBSCRIPTION_OWNED_ELSEWHERE"})
            return False
        supervise(
            execution_prefix,
            destinations,
            stop,
            report=report,
            timeout_seconds=timeout_seconds,
        )
        return True
