from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_configuration import (
    resolve_handler_configuration,
)
from flowweave.shared.errors import DomainError


def config():
    return {
        "model_provider_id": "provider",
        "model_name": "model",
        "capability_version_ids": [],
        "credential_ids": [],
    }


@pytest.mark.parametrize("snapshot,version", [(None, 1), ({}, 1), (config(), 0), (config(), True)])
def test_unknown_configuration_never_uses_current_defaults(snapshot, version):
    with pytest.raises(DomainError):
        resolve_handler_configuration(
            Mock(),
            SimpleNamespace(
                handler_configuration_snapshot_json=snapshot, handler_configuration_version=version
            ),
        )


def test_validator_cannot_mutate_frozen_issue_configuration():
    snapshot = config()

    def validate(db, value):
        value["credential_ids"].append("credential")
        return value

    with patch(
        "flowweave.modules.response_spaces.application.handler_configuration.validate_configuration",
        validate,
    ):
        result = resolve_handler_configuration(
            Mock(),
            SimpleNamespace(
                handler_configuration_snapshot_json=snapshot, handler_configuration_version=2
            ),
        )
    assert snapshot["credential_ids"] == []
    assert result["credential_ids"] == ["credential"]


def test_missing_digest_rejected_before_runtime():
    snapshot = config()
    snapshot["capability_version_ids"] = ["capability"]
    with patch(
        "flowweave.modules.response_spaces.application.handler_configuration.validate_configuration"
    ) as validate:
        with pytest.raises(DomainError):
            resolve_handler_configuration(
                Mock(),
                SimpleNamespace(
                    handler_configuration_snapshot_json=snapshot, handler_configuration_version=1
                ),
            )
    validate.assert_not_called()
