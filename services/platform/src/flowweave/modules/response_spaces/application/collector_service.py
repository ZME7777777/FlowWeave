"""Assemble owned destinations and persistent queues for one terminal source.

Provider must supply an already authorized execution prefix and verified App ID.
The Worker owns cancellation and the dedicated lease engine. No credentials or
caller-selected event destinations are accepted from incoming source payloads.
"""

import hashlib
import threading
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from flowweave.modules.response_spaces.application.collector_bindings import (
    bindings_for_application,
)
from flowweave.modules.response_spaces.application.collector_delivery import (
    CommittedCollectorDelivery,
)
from flowweave.modules.response_spaces.infrastructure.cli_fanout import SpaceDestination
from flowweave.modules.response_spaces.infrastructure.cli_listener import ListenerResult
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.cli_supervisor import (
    supervise,
)
from flowweave.modules.response_spaces.infrastructure.collector_lease import subscription_lease
from flowweave.modules.users.application.security import tenant_bypass


def _valid_argument(value: object) -> bool:
    return isinstance(value, str) and bool(value) and "\x00" not in value


def run_collector(
    sessions: Callable[[], Session],
    lease_engine: Engine,
    *,
    execution_prefix: Sequence[str],
    app_id: str,
    manager_scope: str,
    spool_root: Path,
    stop: threading.Event,
    report: Callable[[dict[str, Any]], None],
    confirm_source_stopped: Callable[[], bool],
    listener: Callable[..., ListenerResult] | None = None,
) -> bool:
    if stop.is_set():
        return False
    if (
        not execution_prefix
        or isinstance(execution_prefix, str | bytes)
        or any(not _valid_argument(part) for part in execution_prefix)
    ):
        raise ValueError("Collector requires a valid authorized execution argument vector")
    if not _valid_argument(app_id) or not app_id.startswith("cli_") or len(app_id) > 120:
        raise ValueError("Collector requires a verified application identity")
    application_queue = hashlib.sha256(app_id.encode()).hexdigest()
    if not spool_root.is_absolute() or spool_root.is_symlink() or not spool_root.is_dir():
        raise ValueError("Collector requires an existing private persistent root")
    if spool_root.stat().st_mode & 0o077:
        raise ValueError("Collector root must not be accessible to other users")
    with tenant_bypass(), sessions() as db:
        bindings = bindings_for_application(db, app_id)
        db.commit()
    if not bindings:
        report({"state": "WAITING", "code": "RESPONSE_COLLECTOR_NO_DESTINATIONS"})
        return False
    with subscription_lease(lease_engine, manager_scope=manager_scope, app_id=app_id) as acquired:
        if not acquired:
            report({"state": "WAITING", "code": "RESPONSE_SUBSCRIPTION_OWNED_ELSEWHERE"})
            return False
        destinations: list[SpaceDestination] = []
        with ExitStack() as cleanup:
            for binding in bindings:
                # UUID-derived paths only; no database display names or event paths.
                owner = str(UUID(binding.owner_user_id))
                space = str(UUID(binding.space_id))
                directory = spool_root
                for segment in (owner, space, application_queue):
                    directory = directory / segment
                    directory.mkdir(mode=0o700, exist_ok=True)
                    if directory.is_symlink() or not directory.is_dir():
                        raise ValueError("Unsafe collector queue directory")
                    if directory.stat().st_mode & 0o077:
                        raise ValueError("Collector queue directory is not private")
                spool = CliSpool(directory / "events.sqlite3")
                cleanup.callback(spool.close)
                destinations.append(
                    SpaceDestination(
                        space,
                        binding.chat_ids,
                        spool,
                        CommittedCollectorDelivery(
                            sessions, owner_user_id=owner, space_id=space, app_id=app_id
                        ),
                    )
                )

            def configuration_current() -> bool:
                # Re-read between bounded subscriptions. Never add/remove a
                # destination halfway through a source event's durable fanout.
                with tenant_bypass(), sessions() as current_db:
                    current = bindings_for_application(current_db, app_id)
                    current_db.commit()
                return current == bindings

            try:
                supervise(
                    execution_prefix,
                    tuple(destinations),
                    stop,
                    report=report,
                    configuration_current=configuration_current,
                    **({"listener": listener} if listener is not None else {}),
                )
            finally:
                # The local docker/HTTP relay exiting does not prove the
                # remote CLI has stopped. Keep ownership until Provider
                # confirms the exact source is physically fenced.
                wait = threading.Event()
                reported = False
                while True:
                    try:
                        confirmed = confirm_source_stopped() is True
                    except Exception:
                        confirmed = False
                    if confirmed:
                        break
                    if not reported:
                        try:
                            report({"state": "FAILED", "code": "RESPONSE_SOURCE_FENCE_PENDING"})
                        except Exception:
                            # Diagnostics cannot bypass physical source fencing.
                            pass
                        reported = True
                    # Deliberately do not use stop.wait(): shutdown commonly
                    # sets stop already, which would turn this into a busy loop.
                    wait.wait(2)
            return True
