import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.response_spaces.application.handler_authorization import (
    authenticate,
    identity,
)
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError

OWNER = "00000000-0000-0000-0000-000000000001"
GRANT = "00000000-0000-0000-0000-000000000002"
TOKEN = f"fwh1.{OWNER}.{GRANT}.{'x' * 43}"


@pytest.mark.parametrize("value", ["", TOKEN.replace("fwh1", "fwr1"), "fwh1.bad.bad.secret"])
def test_rejects_triage_or_malformed_token(value):
    with pytest.raises(DomainError):
        identity(value)


def records():
    grant = SimpleNamespace(
        revoked_at=None,
        expires_at=now() + timedelta(hours=1),
        token_digest=hashlib.sha256(TOKEN.encode()).hexdigest(),
        space_id="space",
        work_id="work",
        binding_id="binding",
        runtime_session_id="runtime",
        native_conversation_id="native",
        work_directory_version_id="directory",
        capability_version_id="capability",
        capability_digest="digest",
    )
    return [
        grant,
        SimpleNamespace(status="ACTIVE"),
        SimpleNamespace(state="RUNNING", issue_id="issue", binding_id="binding"),
        SimpleNamespace(primary_binding_id="binding"),
        SimpleNamespace(
            lifecycle="ACTIVE",
            runtime_session_id="runtime",
            openhands_conversation_id="native",
            work_directory_version_id="directory",
        ),
        SimpleNamespace(capability_type="MCP", capability_version_id="capability", digest="digest"),
    ]


def test_authorized_scope_is_accepted():
    rows = records()
    db = Mock()
    db.scalar.side_effect = rows
    with patch(
        "flowweave.modules.response_spaces.application.handler_authorization.current_user_id",
        return_value=OWNER,
    ):
        assert authenticate(db, TOKEN) is rows[0]


@pytest.mark.parametrize("change", ["revoked", "expired", "issue", "runtime", "capability"])
def test_cannot_move_authority_to_other_issue_or_runtime(change):
    rows = records()
    if change == "revoked":
        rows[0].revoked_at = now()
    if change == "expired":
        rows[0].expires_at = now() - timedelta(seconds=1)
    if change == "issue":
        rows[3].primary_binding_id = "other-binding"
    if change == "runtime":
        rows[4].runtime_session_id = "other-runtime"
    if change == "capability":
        rows[5].digest = "other-digest"
    db = Mock()
    db.scalar.side_effect = rows
    with patch(
        "flowweave.modules.response_spaces.application.handler_authorization.current_user_id",
        return_value=OWNER,
    ):
        with pytest.raises(DomainError):
            authenticate(db, TOKEN)


def test_paused_space_preserves_already_assigned_handler_access():
    rows = records()
    rows[1].status = "PAUSED"
    db = Mock()
    db.scalar.side_effect = rows
    with patch(
        "flowweave.modules.response_spaces.application.handler_authorization.current_user_id",
        return_value=OWNER,
    ):
        assert authenticate(db, TOKEN) is rows[0]


@pytest.mark.parametrize("status", ["ARCHIVED", "UNKNOWN"])
def test_archived_or_unknown_space_cannot_use_handler_grant(status):
    rows = records()
    rows[1].status = status
    db = Mock()
    db.scalar.side_effect = rows
    with patch(
        "flowweave.modules.response_spaces.application.handler_authorization.current_user_id",
        return_value=OWNER,
    ):
        with pytest.raises(DomainError):
            authenticate(db, TOKEN)
