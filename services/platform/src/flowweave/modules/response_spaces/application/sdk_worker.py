"""Official SDK ingress independent of Agent Runtime availability."""

import hashlib
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from flowweave.modules.response_spaces.application.collector_bindings import (
    bindings_for_application,
)
from flowweave.modules.response_spaces.application.collector_delivery import (
    CommittedCollectorDelivery,
)
from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    TerminalFanout,
)
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.provider_batch import persist_provider_page
from flowweave.modules.response_spaces.infrastructure.sdk_process import run_sdk_process
from flowweave.modules.users.application.security import tenant_bypass


def build_sdk_runner(container):
    settings = container.settings
    secret = settings.response_collector_app_secret.get_secret_value()
    if not settings.response_collector_app_id or not secret:
        return None

    def run(stop):
        import fcntl
        import os

        root = Path(settings.workspace_root).absolute() / ".response-sdk"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077:
            raise ValueError("SDK queue root must be private")
        app = hashlib.sha256(settings.response_collector_app_id.encode()).hexdigest()
        fd = os.open(root / (app + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as lock:
            # A filesystem lock spans the receiver and queue consumer lifecycle.
            # Multiple Workers sharing the durable root cannot consume together.
            while not stop.is_set():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    stop.wait(2)
            if stop.is_set():
                return
            source = CliSpool(root / (app + ".sqlite3"))
            try:

                def tick():
                    with tenant_bypass(), container.database.blocking_sessions() as db:
                        bindings = bindings_for_application(db, settings.response_collector_app_id)
                        db.commit()
                    if not bindings:
                        return  # Retain source events until destinations exist.
                    with ExitStack() as cleanup:
                        destinations = []
                        for binding in bindings:
                            directory = root
                            for segment in (
                                str(UUID(binding.owner_user_id)),
                                str(UUID(binding.space_id)),
                            ):
                                directory = directory / segment
                                directory.mkdir(mode=0o700, exist_ok=True)
                                if directory.is_symlink() or directory.stat().st_mode & 0o077:
                                    raise ValueError("Unsafe SDK destination queue")
                            spool = CliSpool(directory / (app + ".sqlite3"))
                            cleanup.callback(spool.close)
                            destinations.append(
                                SpaceDestination(
                                    binding.space_id,
                                    binding.chat_ids,
                                    spool,
                                    CommittedCollectorDelivery(
                                        container.database.blocking_sessions,
                                        owner_user_id=binding.owner_user_id,
                                        space_id=binding.space_id,
                                        app_id=settings.response_collector_app_id,
                                    ),
                                )
                            )
                        fanout = TerminalFanout(tuple(destinations))
                        persist_provider_page(
                            {"events": source.pending(100)}, fanout, source.acknowledge
                        )
                        results = fanout.flush()
                        container.metrics.gauge(
                            "flowweave_response_collector_failed",
                            int(any(r.deferred for r in results.values())),
                        )

                def safe_tick():
                    try:
                        tick()
                    except Exception:
                        container.metrics.gauge("flowweave_response_collector_failed", 1)

                while not stop.is_set():
                    run_sdk_process(
                        app_id=settings.response_collector_app_id,
                        app_secret=secret,
                        spool_path=root / (app + ".sqlite3"),
                        stop=stop,
                        tick=safe_tick,
                    )
                    if not stop.is_set():
                        container.metrics.gauge("flowweave_response_collector_failed", 1)
                        stop.wait(5)
            finally:
                source.close()

    return run
