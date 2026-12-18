"""Only explicitly governed shared runtime roots may be allocated."""

from types import SimpleNamespace

import pytest

from flowweave.modules.agent_workspaces.application.service import _relative_root
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize("scope", ["platform-default", "response-spaces"])
def test_allowed_root(scope):
    assert str(_relative_root(SimpleNamespace(scope_key=scope))) == f".agent-workspaces/{scope}"


@pytest.mark.parametrize(
    "scope", ["../other", "/tmp/runtime", "response-spaces/other", "arbitrary"]
)
def test_other_scopes_rejected(scope):
    with pytest.raises(DomainError):
        _relative_root(SimpleNamespace(scope_key=scope))
