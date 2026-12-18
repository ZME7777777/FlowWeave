"""Token envelope and batch boundary regressions, without network/database."""

import pytest
from sqlalchemy.dialects import postgresql

from flowweave.modules.response_spaces.application.tool_authorization import identity
from flowweave.modules.response_spaces.infrastructure.models import ResponseTriageBatch
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize("token", ["", "fwr1.bad.bad.secret", "other.a.b.c", "fwr1." + "x" * 600])
def test_invalid_token_identity(token):
    with pytest.raises(DomainError):
        identity(token)


def test_valid_token_identity():
    owner = "00000000-0000-0000-0000-000000000001"
    grant = "00000000-0000-0000-0000-000000000002"
    assert identity(f"fwr1.{owner}.{grant}.{'x' * 43}") == (owner, grant)


def test_active_batch_index_contains_inflight_states():
    index = next(i for i in ResponseTriageBatch.__table__.indexes if i.unique)
    predicate = str(
        index.dialect_options["postgresql"]["where"].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    for state in ("CLAIMED", "DISPATCHING", "RUNNING"):
        assert state in predicate


@pytest.mark.parametrize(
    "space_status,batch_state,accepted",
    [
        ("ACTIVE", "RUNNING", True),
        ("PAUSED", "RUNNING", True),
        ("ARCHIVED", "RUNNING", False),
        ("PAUSED", "SUCCEEDED", False),
    ],
)
def test_assigned_batch_pause_and_terminal_authorization(space_status, batch_state, accepted):
    import hashlib
    from datetime import timedelta
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from flowweave.modules.response_spaces.application.tool_authorization import authenticate
    from flowweave.shared.database import now

    owner = "00000000-0000-0000-0000-000000000001"
    grant_id = "00000000-0000-0000-0000-000000000002"
    token = f"fwr1.{owner}.{grant_id}.{'x' * 43}"
    grant = SimpleNamespace(
        token_digest=hashlib.sha256(token.encode()).hexdigest(),
        revoked_at=None,
        expires_at=now() + timedelta(hours=1),
        space_id="space",
        batch_id="batch",
        binding_id="binding",
        runtime_session_id="runtime",
        native_conversation_id="native",
        work_directory_version_id="directory",
        fencing_generation=2,
        capability_version_id="capability",
        capability_digest="digest",
    )
    db = Mock()
    db.scalar.side_effect = [
        grant,
        SimpleNamespace(status=space_status),
        SimpleNamespace(state=batch_state, triage_session_id="segment", fencing_generation=2),
        SimpleNamespace(binding_id="binding", state="ACTIVE"),
        SimpleNamespace(
            lifecycle="ACTIVE",
            runtime_session_id="runtime",
            openhands_conversation_id="native",
            work_directory_version_id="directory",
        ),
        SimpleNamespace(capability_type="MCP", capability_version_id="capability", digest="digest"),
    ]
    with patch(
        "flowweave.modules.response_spaces.application.tool_authorization.current_user_id",
        return_value=owner,
    ):
        if accepted:
            assert authenticate(db, token) is grant
        else:
            with pytest.raises(DomainError):
                authenticate(db, token)
