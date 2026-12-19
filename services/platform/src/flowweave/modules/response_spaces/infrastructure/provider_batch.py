"""Durably fan out a Provider page before acknowledging its source records."""

from collections.abc import Callable
from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_fanout import TerminalFanout


def persist_provider_page(
    page: dict[str, Any], fanout: TerminalFanout, acknowledge: Callable[[list[int]], Any]
) -> int:
    """ACK means durable destination queues, not successful downstream delivery.

    A failed ACK safely replays the page through each queue's source identity.
    Validate the complete page first; malformed pages must not partly mutate it.
    """
    events = page.get("events")
    if not isinstance(events, list) or len(events) > 100:
        raise ValueError("Invalid Provider event page")
    sequences: list[int] = []
    for item in events:
        if (
            not isinstance(item, dict)
            or type(item.get("sequence")) is not int
            or item["sequence"] < 1
            or not isinstance(item.get("payload"), dict)
        ):
            raise ValueError("Invalid Provider event record")
        sequences.append(item["sequence"])
    if len(set(sequences)) != len(sequences):
        raise ValueError("Duplicate Provider event sequence")
    for item in events:
        fanout.persist(item["payload"])
    if sequences:
        acknowledge(sequences)
    return len(sequences)
