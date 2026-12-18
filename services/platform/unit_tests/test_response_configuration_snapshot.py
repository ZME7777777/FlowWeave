from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.configuration import validate_configuration
from flowweave.shared.errors import DomainError


def config():
    return {
        "model_provider_id": "provider",
        "model_name": "model",
        "capability_version_ids": ["cap-a"],
        "credential_ids": [],
        "capability_versions": [{"version_id": "cap-a", "digest": "original"}],
    }


def validate(value, digest="original"):
    db = Mock()
    db.scalar.side_effect = [
        SimpleNamespace(id="provider"),
        SimpleNamespace(supported_reasoning_efforts=[]),
    ]
    published = SimpleNamespace(
        package=SimpleNamespace(capability_type="SKILL", capability_key="sample"),
        version=SimpleNamespace(digest=digest),
    )
    with (
        patch(
            "flowweave.modules.response_spaces.application.configuration.current_user_id",
            return_value="owner",
        ),
        patch(
            "flowweave.modules.response_spaces.application.configuration.resolve_version",
            return_value=published,
        ),
    ):
        return validate_configuration(db, value)


def test_existing_snapshot_is_preserved():
    assert validate(config())["capability_versions"] == config()["capability_versions"]


def test_digest_change_is_not_silently_refrozen():
    with pytest.raises(DomainError) as error:
        validate(config(), digest="changed")
    assert error.value.code == "RESPONSE_CAPABILITY_DIGEST_MISMATCH"


@pytest.mark.parametrize(
    "snapshot",
    [
        [],
        [{"version_id": "other", "digest": "original"}],
        [{"version_id": "cap-a"}],
        [{"version_id": [], "digest": "original"}],
    ],
)
def test_malformed_snapshot_fails_closed(snapshot):
    value = config()
    value["capability_versions"] = snapshot
    with pytest.raises(DomainError):
        validate(value)
