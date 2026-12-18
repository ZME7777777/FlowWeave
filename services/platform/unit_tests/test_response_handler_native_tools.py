"""Existing native MCP registration is authoritative during grant preparation."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.handler_native_tools import prepare


def test_new_handler_grant_reuses_existing_native_capability():
    db = Mock()
    work = SimpleNamespace(
        id="batch",
        issue_id="segment",
        space_id="space",
        state="DISPATCHING",
        binding_id="binding",
    )
    issue = SimpleNamespace(primary_binding_id="binding")
    reference = SimpleNamespace(capability_version_id="frozen-version", digest="frozen-digest")
    db.scalar.side_effect = [work, issue, reference, None]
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
    prefix = "flowweave.modules.response_spaces.application.handler_native_tools."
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
    assert result == {"FLOWWEAVE_RESPONSE_HANDLER_ACCESS": "test-token"}
    grant = db.add.call_args.args[0]
    assert grant.capability_version_id == "frozen-version"
    assert grant.capability_digest == "frozen-digest"
    assert grant.work_id == "batch"
    assert grant.fencing_generation == 1


def test_finished_handler_is_not_restarted_or_given_new_access():
    import pytest

    from flowweave.modules.response_spaces.application.handler_native_tools import (
        update_native_access,
    )
    from flowweave.shared.errors import DomainError

    binding = SimpleNamespace(owner_user_id="owner", lifecycle="ACTIVE")
    runtime = Mock()
    runtime.input_readiness.return_value = SimpleNamespace(execution_status="finished", ready=True)
    prefix = "flowweave.modules.response_spaces.application.handler_native_tools."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(
            "flowweave.modules.agent_sessions.application.conversations.usage_reconciliation_handle"
        ),
        patch("flowweave.runtime.dependencies.get_runtime", return_value=runtime),
        patch(prefix + "prepare") as prepare_grant,
    ):
        with pytest.raises(DomainError) as failure:
            update_native_access(Mock(), "work", binding)
    assert failure.value.code == "RESPONSE_HANDLER_CONVERSATION_FINISHED"
    prepare_grant.assert_not_called()
    runtime.update_conversation_secrets.assert_not_called()
    runtime.run.assert_not_called()
