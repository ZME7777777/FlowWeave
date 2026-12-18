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
