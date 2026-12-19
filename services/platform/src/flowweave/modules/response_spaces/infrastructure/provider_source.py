"""Worker adapter for bounded Provider collection and durable source ACK."""

from typing import Any

from flowweave.modules.response_spaces.infrastructure.cli_fanout import TerminalFanout
from flowweave.modules.response_spaces.infrastructure.provider_batch import persist_provider_page


def collect_provider_page(client, resource: dict[str, Any], app_id: str, fanout: TerminalFanout):
    """Keep command execution in Provider; never transmit runtime secrets here."""
    if "runtime_secret_key" in resource:
        raise ValueError("Collector requests must not carry Runtime secrets")
    scope = client.manager_scope
    if not isinstance(scope, str) or not scope:
        raise ValueError("Provider manager scope is required")
    if resource.get("manager_scope", scope) != scope:
        raise ValueError("Collector resource manager scope mismatch")
    resource = {**resource, "manager_scope": scope}
    page = client.post(
        "/v1/response-collector/collect",
        {"resource": resource, "app_id": app_id, "timeout_seconds": 30},
        timeout=85,
    )

    def acknowledge(sequences):
        receipt = client.post(
            "/v1/response-collector/ack",
            {"app_id": app_id, "sequences": sequences},
            timeout=15,
        )
        if receipt.get("acknowledged") is not True:
            raise RuntimeError("Provider source acknowledgement was not confirmed")

    persisted = persist_provider_page(page, fanout, acknowledge)
    listener = page.get("listener")
    if listener is not None and (
        not isinstance(listener, dict)
        or listener.get("ready") is not True
        or type(listener.get("exit_code")) is not int
        or listener["exit_code"] != 0
        or listener.get("reason") != "EXITED"
    ):
        # The received page is durable even when the subscription failed.
        # Never echo source diagnostics or report this cycle as healthy.
        raise RuntimeError("Provider subscription did not complete successfully")
    return persisted
