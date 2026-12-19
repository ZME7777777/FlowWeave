"""Worker bootstrap for the governed Provider event source."""

import hashlib
import logging
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from flowweave.modules.response_spaces.application.collector_bindings import (
    bindings_for_application,
)
from flowweave.modules.response_spaces.application.collector_delivery import (
    CommittedCollectorDelivery,
)
from flowweave.modules.response_spaces.application.collector_runtime import (
    collector_resource_payload,
)
from flowweave.modules.response_spaces.infrastructure.cli_fanout import (
    SpaceDestination,
    TerminalFanout,
)
from flowweave.modules.response_spaces.infrastructure.cli_spool import CliSpool
from flowweave.modules.response_spaces.infrastructure.provider_source import collect_provider_page
from flowweave.modules.users.application.security import tenant_bypass
from flowweave.shared.infrastructure.docker_controller import DockerControllerClient

logger = logging.getLogger(__name__)


def build_collector_runner(container):
    settings = container.settings
    if (
        not settings.response_collector_app_id
        or not settings.response_workspace_environment_version_id
    ):
        return None
    if settings.docker_controller_mode != "remote":
        raise ValueError("Response Worker requires the remote Runtime Provider")

    def run(stop):
        # Only the Worker principal may invoke the collection routes.
        client = DockerControllerClient(
            settings.model_copy(
                update={
                    "docker_controller_api_key": (
                        settings.docker_controller_worker_api_key
                        or settings.docker_controller_api_key
                    ),
                }
            ),
            http_transport=container.http_transport,
        )
        root = Path(settings.workspace_root).absolute() / ".response-collector"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077:
            raise ValueError("Response collector queue root must be a private directory")
        application = hashlib.sha256(settings.response_collector_app_id.encode()).hexdigest()
        retry_delay = 2
        while not stop.is_set():
            try:
                with tenant_bypass(), container.database.blocking_sessions() as db:
                    bindings = bindings_for_application(db, settings.response_collector_app_id)
                    resource = collector_resource_payload(
                        db,
                        environment_version_id=settings.response_workspace_environment_version_id,
                    )
                    db.commit()
                if not bindings or resource is None:
                    stop.wait(5)
                    continue
                with ExitStack() as cleanup:
                    destinations = []
                    for binding in bindings:
                        directory = root
                        for segment in (
                            str(UUID(binding.owner_user_id)),
                            str(UUID(binding.space_id)),
                            application,
                        ):
                            directory = directory / segment
                            directory.mkdir(mode=0o700, exist_ok=True)
                            if (
                                directory.is_symlink()
                                or not directory.is_dir()
                                or directory.stat().st_mode & 0o077
                            ):
                                raise ValueError("Unsafe response collector queue directory")
                        spool = CliSpool(directory / "events.sqlite3")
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
                    deliveries = fanout.flush()
                    if not stop.is_set():
                        collect_provider_page(
                            client, resource, settings.response_collector_app_id, fanout
                        )
                        deliveries = fanout.flush()
                failed = any(result.deferred for result in deliveries.values())
                container.metrics.gauge("flowweave_response_collector_failed", int(failed))
                retry_delay = min(60, retry_delay * 2) if failed else 2
            except Exception:
                # Never log source messages, credentials, or exception bodies.
                container.metrics.gauge("flowweave_response_collector_failed", 1)
                logger.warning("Response collector cycle failed; durable queues retained")
                retry_delay = min(60, retry_delay * 2)
            stop.wait(retry_delay)

    return run
