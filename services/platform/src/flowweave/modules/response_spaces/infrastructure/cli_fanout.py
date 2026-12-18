"""Route one terminal subscription to independently acknowledged space queues."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_collector import (
    canonical_event,
    source_identity,
)
from flowweave.modules.response_spaces.infrastructure.cli_delivery import DeliveryResult, drain
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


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
                or any(
                    not isinstance(chat, str) or not chat.startswith("oc_") or len(chat) > 200
                    for chat in item.chat_ids
                )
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
