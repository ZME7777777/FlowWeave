from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.runtime_environment import (
    selected_environment_digest,
)
from flowweave.shared.errors import DomainError

PREFIX = "flowweave.modules.response_spaces.application.runtime_environment."
DIGEST = "sha256:" + "a" * 64


def settings(version="version", digest=""):
    return SimpleNamespace(
        response_workspace_environment_version_id=version, response_workspace_runtime_image=digest
    )


def test_published_version_identity_is_validated():
    db = Mock()
    version = SimpleNamespace(
        id="version",
        image_digest=DIGEST,
        manifest_json={"frozen": True},
        runtime_capabilities=["browser"],
        runtime_protocol_profile="OH_FW_V5",
    )
    with (
        patch(PREFIX + "get_settings", return_value=settings()),
        patch(PREFIX + "lock_referenceable_version", return_value=version) as resolve,
        patch(PREFIX + "validate_runtime_manifest") as validate,
    ):
        assert selected_environment_digest(db) == DIGEST
    resolve.assert_called_once_with(db, "version")
    validate.assert_called_once_with(
        {"frozen": True},
        environment_version_id="version",
        expected_runtime_capabilities=("browser",),
        runtime_protocol_profile="OH_FW_V5",
    )


@pytest.mark.parametrize(
    "config,version,code",
    [
        (settings(version=""), None, "RESPONSE_RUNTIME_ENVIRONMENT_REQUIRED"),
        (settings(), None, "RESPONSE_RUNTIME_ENVIRONMENT_UNAVAILABLE"),
        (
            settings(),
            SimpleNamespace(image_digest="floating-tag"),
            "RESPONSE_RUNTIME_IMAGE_INVALID",
        ),
    ],
)
def test_invalid_environment_does_not_fall_back(config, version, code):
    with (
        patch(PREFIX + "get_settings", return_value=config),
        patch(PREFIX + "lock_referenceable_version", return_value=version),
        patch(PREFIX + "validate_runtime_manifest"),
    ):
        with pytest.raises(DomainError) as failure:
            selected_environment_digest(Mock())
    assert failure.value.code == code


def test_digest_conflict_rejected():
    version = SimpleNamespace(
        id="version",
        image_digest=DIGEST,
        manifest_json={},
        runtime_capabilities=[],
        runtime_protocol_profile="OH_FW_V5",
    )
    with (
        patch(PREFIX + "get_settings", return_value=settings(digest="sha256:" + "b" * 64)),
        patch(PREFIX + "lock_referenceable_version", return_value=version),
        patch(PREFIX + "validate_runtime_manifest"),
    ):
        with pytest.raises(DomainError) as failure:
            selected_environment_digest(Mock())
    assert failure.value.code == "RESPONSE_RUNTIME_IMAGE_CONFLICT"


def test_response_protocol_is_resolved_from_matching_published_image():
    from flowweave.modules.response_spaces.application.runtime_environment import (
        selected_environment_profile,
    )

    version = SimpleNamespace(image_digest=DIGEST, runtime_protocol_profile="OH_FW_V5")
    with patch(PREFIX + "_selected_environment", return_value=version):
        assert selected_environment_profile(Mock(), DIGEST) == "OH_FW_V5"
        with pytest.raises(DomainError) as exc:
            selected_environment_profile(Mock(), "sha256:" + "b" * 64)
    assert exc.value.code == "RESPONSE_RUNTIME_IMAGE_CONFLICT"


def test_response_generation_spec_freezes_terminal_version_identity():
    from flowweave.modules.response_spaces.application.runtime_environment import (
        selected_environment_spec,
    )

    version = SimpleNamespace(
        environment_id="terminal",
        id="version",
        version_no=1,
        image_digest=DIGEST,
    )
    with patch(PREFIX + "_selected_environment", return_value=version):
        assert selected_environment_spec(Mock(), DIGEST) == {
            "environment_id": "terminal",
            "environment_version_id": "version",
            "environment_version_no": 1,
        }
        with pytest.raises(DomainError):
            selected_environment_spec(Mock(), "sha256:" + "b" * 64)
