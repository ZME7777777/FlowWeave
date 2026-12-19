"""Route one terminal subscription to independently acknowledged space queues."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

from flowweave.modules.response_spaces.infrastructure.cli_collector import (
    canonical_event,
    source_identity,
)
from flowweave.modules.response_spaces.infrastructure.cli_delivery import DeliveryResult, drain
from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


class TerminalCycleResult(TypedDict):
    listener: ListenerResult | None
    destinations: dict[str, DeliveryResult]


def _valid_chat(value: object) -> bool:
    return isinstance(value, str) and value.startswith("oc_") and len(value) <= 200


@dataclass(frozen=True)
class SpaceDestination:
    space_id: str
    chat_ids: frozenset[str]
    spool: CliSpool
    deliver: Callable[[dict[str, Any]], dict[str, Any]]


class TerminalFanout:
    """Trusted bindings come from configuration, never incoming event fields.

    Source ingestion persists every matching destination before attempting any
    network/database delivery. A destination outage therefore cannot prevent
    another matching space from durably recording or acknowledging the event.
    """

    def __init__(self, destinations: tuple[SpaceDestination, ...]) -> None:
        identifiers = [item.space_id for item in destinations]
        if not destinations or len(set(identifiers)) != len(identifiers):
            raise ValueError("Collector destinations must be nonempty and unique")
        if len({id(item.spool) for item in destinations}) != len(destinations):
            raise ValueError("Each response space requires an independent spool")
        for item in destinations:
            if (
                not item.space_id
                or not item.chat_ids
                or any(not _valid_chat(chat) for chat in item.chat_ids)
            ):
                raise ValueError("Invalid trusted response destination")
        self.destinations = destinations

    def persist(self, event: Mapping[str, Any]) -> tuple[str, ...]:
        matching = tuple(
            item for item in self.destinations if event.get("chat_id") in item.chat_ids
        )
        if not matching:
            return ()
        payload = canonical_event(dict(event))
        identity = source_identity(payload)
        for item in matching:
            # On storage failure propagate: never claim the source was durable.
            # Retrying the source safely reuses each destination's stable key.
            item.spool.append(identity, payload)
        return tuple(item.space_id for item in matching)

    def flush(self, *, limit: int = 50) -> dict[str, DeliveryResult]:
        return {
            item.space_id: drain(item.spool, item.deliver, limit=limit)
            for item in self.destinations
        }


def collect_terminal_cycle(
    execution_prefix: Sequence[str],
    destinations: tuple[SpaceDestination, ...],
    stop: threading.Event,
    *,
    timeout_seconds: int = 60,
    listener: Callable[..., ListenerResult] | None = None,
) -> TerminalCycleResult:
    """Consume one CLI subscription and persist all destination copies first.

    Failed destinations are retried on the next cycle; other destinations keep
    receiving and acknowledging within the current cycle. The caller owns the
    terminal lease and the lifetimes of each persistent spool.
    """
    from flowweave.modules.response_spaces.infrastructure.cli_listener import consume

    fanout = TerminalFanout(destinations)
    deferred: set[str] = set()
    acknowledged = {item.space_id: 0 for item in destinations}
    for item in destinations:
        while not stop.is_set() and item.spool.pending(1):
            result = drain(item.spool, item.deliver)
            acknowledged[item.space_id] += result.acknowledged
            if result.deferred:
                deferred.add(item.space_id)
                break

    if stop.is_set():
        return {
            "listener": None,
            "destinations": {
                item.space_id: DeliveryResult(
                    acknowledged[item.space_id], bool(item.spool.pending(1))
                )
                for item in destinations
            },
        }

    def receive(event: dict[str, Any]) -> None:
        persisted = fanout.persist(event)
        for item in destinations:
            if item.space_id not in persisted or item.space_id in deferred:
                continue
            result = drain(item.spool, item.deliver)
            acknowledged[item.space_id] += result.acknowledged
            if result.deferred:
                deferred.add(item.space_id)

    listener_result = (listener or consume)(
        execution_prefix, receive, stop, timeout_seconds=timeout_seconds
    )
    return {
        "listener": listener_result,
        "destinations": {
            item.space_id: DeliveryResult(acknowledged[item.space_id], bool(item.spool.pending(1)))
            for item in destinations
        },
    }
