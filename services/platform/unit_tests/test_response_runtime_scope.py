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


def test_response_recovery_never_resolves_default_agent_image():
    import ast
    from pathlib import Path

    tree = ast.parse(
        (
            Path(__file__).parents[1]
            / "src/flowweave/modules/agent_workspaces/application/service.py"
        ).read_text()
    )
    guarded = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        body_text = "\n".join(ast.unparse(child) for child in node.body)
        if "selected_image = resolve_setup_image" in body_text:
            guarded.append(ast.unparse(node.test))
    assert guarded
    assert all("workspace.scope_key != _RESPONSE_SCOPE_KEY" in condition for condition in guarded)
