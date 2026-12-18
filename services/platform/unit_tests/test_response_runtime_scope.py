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


def test_response_provisioning_recovery_uses_dedicated_scope_and_existing_guard():
    from unittest.mock import Mock, patch

    from flowweave.modules.agent_workspaces.application.service import (
        recover_response_agent_workspace_runtime_task,
    )

    workspace = SimpleNamespace(id="response-workspace", desired_state="RUNNING")
    runtime = SimpleNamespace(id="response-runtime")
    db = Mock()
    db.scalar.side_effect = [workspace, runtime]
    with patch(
        "flowweave.modules.agent_workspaces.application.service._reset_terminal_runtime_task",
        return_value=True,
    ) as recover:
        assert recover_response_agent_workspace_runtime_task(db) is True
    recover.assert_called_once_with(db, workspace, runtime)
    statement = db.scalar.call_args_list[0].args[0]
    assert "response-spaces" in statement.compile().params.values()


def test_response_maintenance_runtime_is_not_recovered():
    from unittest.mock import Mock, patch

    from flowweave.modules.agent_workspaces.application.service import (
        recover_response_agent_workspace_runtime_task,
    )

    db = Mock()
    db.scalar.return_value = SimpleNamespace(desired_state="MAINTENANCE")
    with patch(
        "flowweave.modules.agent_workspaces.application.service._reset_terminal_runtime_task"
    ) as recover:
        assert recover_response_agent_workspace_runtime_task(db) is False
    recover.assert_not_called()
