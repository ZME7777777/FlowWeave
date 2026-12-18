"""One bounded collection cycle with durable replay before reconnecting."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_delivery import drain
from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult, consume
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool


@dataclass(frozen=True)
class CollectionResult:
    listener: ListenerResult | None
    acknowledged: int
    deferred: bool


def source_identity(event: dict[str, Any]) -> str:
    """Delivery IDs change on retries; message identity and revision do not."""
    message_id, chat_id = event.get("message_id"), event.get("chat_id")
    revision = event.get("update_time")
    if not isinstance(message_id, str) or not message_id or not isinstance(chat_id, str):
        raise ValueError("Missing CLI message identity")
    if revision is not None and (not isinstance(revision, str) or not revision.isdecimal()):
        raise ValueError("Invalid CLI message revision")
    return hashlib.sha256(
        json.dumps([chat_id, message_id, revision], separators=(",", ":")).encode()
    ).hexdigest()


def canonical_event(event: dict[str, Any]) -> dict[str, Any]:
    # Transport metadata differs across retries; retain business/source data.
    return {key: value for key, value in event.items() if key not in {"event_id", "timestamp"}}


def collect_cycle(
    execution_prefix: Sequence[str],
    spool: CliSpool,
    deliver: Callable[[dict[str, Any]], dict[str, Any]],
    stop: threading.Event,
    *,
    timeout_seconds: int = 60,
    allowed_chat_ids: frozenset[str] | None = None,
) -> CollectionResult:
    if allowed_chat_ids is not None and (
        not allowed_chat_ids
        or any(
            not isinstance(value, str) or not value.startswith("oc_") or len(value) > 200
            for value in allowed_chat_ids
        )
    ):
        raise ValueError("Invalid trusted chat allowlist")
    acknowledged = 0
    # Flush all pending pages before reconnecting; never grow an unbounded
    # backlog merely because the remote destination is currently unavailable.
    while not stop.is_set():
        result = drain(spool, deliver)
        acknowledged += result.acknowledged
        if result.deferred:
            return CollectionResult(None, acknowledged, True)
        if not spool.pending(1):
            break
    if stop.is_set():
        return CollectionResult(None, acknowledged, False)

    delivery_deferred = False

    def persist(event: dict[str, Any]) -> None:
        nonlocal acknowledged, delivery_deferred
        # The application event stream can contain unrelated groups. Scope
        # filtering happens before queueing so an unrelated group cannot block
        # every later delivery with NO_ENABLED_TRIGGER. This allowlist must
        # come from the authenticated stored listener binding, never the event.
        if allowed_chat_ids is not None and event.get("chat_id") not in allowed_chat_ids:
            return
        spool.append(source_identity(event), canonical_event(event))
        # Delivery occurs only after the durable write. Any transient failure
        # retains the row for the next attempt; it cannot lose the event.
        delivery = drain(spool, deliver)
        acknowledged += delivery.acknowledged
        if delivery.deferred:
            delivery_deferred = True
            raise DeferredDelivery()

    try:
        listener = consume(execution_prefix, persist, stop, timeout_seconds=timeout_seconds)
    except DeferredDelivery:
        if not delivery_deferred:
            raise
        return CollectionResult(None, acknowledged, True)
    final = drain(spool, deliver) if not stop.is_set() else None
    return CollectionResult(
        listener,
        acknowledged + (final.acknowledged if final else 0),
        final.deferred if final else bool(spool.pending(1)),
    )


class DeferredDelivery(Exception):
    """Stop the consumer gracefully while its durable event awaits retry."""
