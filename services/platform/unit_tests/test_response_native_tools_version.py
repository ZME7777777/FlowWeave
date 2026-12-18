"""Existing native MCP registration is authoritative during grant preparation."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.native_tools import prepare


def test_new_batch_grant_reuses_existing_native_capability():
    db = Mock()
    batch = SimpleNamespace(
        id="batch",
        triage_session_id="segment",
        space_id="space",
        state="DISPATCHING",
        fencing_generation=2,
    )
    segment = SimpleNamespace(binding_id="binding")
    reference = SimpleNamespace(capability_version_id="frozen-version", digest="frozen-digest")
    db.scalar.side_effect = [batch, segment, reference, None]
    binding = SimpleNamespace(
        id="binding",
        owner_user_id="owner",
        work_directory_version_id="directory-version",
        runtime_session_id="runtime",
        openhands_conversation_id="native-conversation",
    )
    published = SimpleNamespace(
        version=SimpleNamespace(id="frozen-version", digest="frozen-digest"),
        blob=SimpleNamespace(id="blob", content_hash="hash"),
    )
    prefix = "flowweave.modules.response_spaces.application.native_tools."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "resolve_version", return_value=published) as resolve,
        patch(prefix + "ensure_platform_mcp") as install,
        patch(prefix + "encrypt_secret", return_value=b"encrypted"),
        patch(prefix + "decrypt_secret", return_value="test-token"),
    ):
        result = prepare(db, "batch", binding)
    resolve.assert_called_once_with(db, "frozen-version")
    install.assert_not_called()
    assert result == {"FLOWWEAVE_RESPONSE_ACCESS": "test-token"}
    grant = db.add.call_args.args[0]
    assert grant.capability_version_id == "frozen-version"
    assert grant.capability_digest == "frozen-digest"
    assert grant.batch_id == "batch"
    assert grant.fencing_generation == 2


def test_existing_grant_cannot_move_to_another_runtime():
    from datetime import timedelta

    import pytest

    from flowweave.shared.database import now
    from flowweave.shared.errors import DomainError

    db = Mock()
    batch = SimpleNamespace(
        id="batch",
        triage_session_id="segment",
        space_id="space",
        state="DISPATCHING",
        fencing_generation=2,
    )
    segment = SimpleNamespace(binding_id="binding")
    binding = SimpleNamespace(
        id="binding",
        owner_user_id="owner",
        work_directory_version_id="directory-version",
        runtime_session_id="new-runtime",
        openhands_conversation_id="native-conversation",
    )
    grant = SimpleNamespace(
        binding_id="binding",
        space_id="space",
        runtime_session_id="old-runtime",
        native_conversation_id="native-conversation",
        work_directory_version_id="directory-version",
        fencing_generation=2,
        revoked_at=None,
        expires_at=now() + timedelta(hours=1),
    )
    db.scalar.side_effect = [batch, segment, None, grant]
    prefix = "flowweave.modules.response_spaces.application.native_tools."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "resolve_version") as resolve,
    ):
        with pytest.raises(DomainError) as failure:
            prepare(db, "batch", binding)
    assert failure.value.code == "RESPONSE_NATIVE_GRANT_INVALID"
    resolve.assert_not_called()
    db.commit.assert_not_called()
