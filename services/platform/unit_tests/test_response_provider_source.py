from unittest.mock import Mock

import pytest

from flowweave.modules.response_spaces.infrastructure.provider_source import collect_provider_page


def test_worker_persists_before_provider_ack():
    order = []
    client, fanout = Mock(), Mock()
    client.manager_scope = "trusted-manager"
    client.post.side_effect = [
        {"events": [{"sequence": 1, "payload": {"message_id": "om_test"}}]},
        {"acknowledged": True},
    ]
    fanout.persist.side_effect = lambda _: order.append("persisted")
    assert collect_provider_page(client, {"id": "resource"}, "cli_test", fanout) == 1
    assert order == ["persisted"]
    assert client.post.call_args_list[1].args == (
        "/v1/response-collector/ack",
        {"app_id": "cli_test", "sequences": [1]},
    )


def test_worker_rejects_secret_before_network_request():
    client = Mock()
    with pytest.raises(ValueError):
        collect_provider_page(client, {"runtime_secret_key": "private"}, "cli_test", Mock())
    client.post.assert_not_called()


def test_worker_does_not_ack_failed_destination_persistence():
    client, fanout = Mock(), Mock()
    client.manager_scope = "trusted-manager"
    client.post.return_value = {"events": [{"sequence": 1, "payload": {}}]}
    fanout.persist.side_effect = OSError("storage failed")
    with pytest.raises(OSError):
        collect_provider_page(client, {}, "cli_test", fanout)
    assert client.post.call_count == 1


def test_resource_scope_is_injected_without_mutating_input():
    client, fanout = Mock(), Mock()
    client.manager_scope = "trusted-manager"
    client.post.return_value = {"events": []}
    resource = {"id": "resource"}
    assert collect_provider_page(client, resource, "cli_test", fanout) == 0
    assert resource == {"id": "resource"}
    assert client.post.call_args.args[1]["resource"]["manager_scope"] == "trusted-manager"


def test_conflicting_resource_scope_rejected_before_network():
    client = Mock()
    client.manager_scope = "trusted-manager"
    with pytest.raises(ValueError, match="scope mismatch"):
        collect_provider_page(
            client, {"manager_scope": "other-manager"}, "cli_test", Mock()
        )
    client.post.assert_not_called()
