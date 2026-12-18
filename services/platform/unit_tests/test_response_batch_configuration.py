from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.batch_configuration import (
    resolve_batch_configuration,
)
from flowweave.shared.errors import DomainError


def snapshot():
    return {
        "model_provider_id": "provider",
        "model_name": "model",
        "capability_version_ids": [],
        "credential_ids": [],
    }


@pytest.mark.parametrize(
    "config,version",
    [(None, None), ({}, 1), (snapshot(), None), (snapshot(), 0), (snapshot(), True)],
)
def test_unknown_snapshot_never_uses_current_defaults(config, version):
    with pytest.raises(DomainError):
        resolve_batch_configuration(
            Mock(),
            SimpleNamespace(configuration_snapshot_json=config, configuration_version=version),
        )


def test_validator_cannot_mutate_persisted_snapshot():
    original = snapshot()

    def validate(db, value):
        value["credential_ids"].append("added")
        return value

    with patch(
        "flowweave.modules.response_spaces.application.batch_configuration.validate_configuration",
        validate,
    ):
        result = resolve_batch_configuration(
            Mock(), SimpleNamespace(configuration_snapshot_json=original, configuration_version=1)
        )
    assert original["credential_ids"] == []
    assert result["credential_ids"] == ["added"]


def test_capabilities_require_frozen_digests():
    config = snapshot()
    config["capability_version_ids"] = ["capability"]
    with pytest.raises(DomainError):
        resolve_batch_configuration(
            Mock(), SimpleNamespace(configuration_snapshot_json=config, configuration_version=1)
        )
