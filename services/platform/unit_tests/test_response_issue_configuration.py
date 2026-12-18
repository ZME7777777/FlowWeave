from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowweave.modules.response_spaces.application.issues import create_issue


def test_issue_freezes_handler_configuration_without_aliasing_space_defaults():
    config = {
        "model_provider_id": "provider",
        "model_name": "model",
        "capability_version_ids": ["capability"],
        "credential_ids": [],
    }
    space = SimpleNamespace(handler_configuration_version=4, handler_configuration_json=config)
    db = Mock()
    db.scalar.return_value = 2
    prefix = "flowweave.modules.response_spaces.application.issues."
    with (
        patch(prefix + "current_user_id", return_value="owner"),
        patch(prefix + "read_space", return_value=space),
        patch(prefix + "project", return_value={"id": "issue"}),
    ):
        create_issue(db, "space", "Investigate error", "service")
    issue = db.add.call_args.args[0]
    assert issue.handler_configuration_version == 4
    assert issue.handler_configuration_snapshot_json == config
    config["capability_version_ids"].append("later-change")
    assert issue.handler_configuration_snapshot_json["capability_version_ids"] == ["capability"]
    assert issue.issue_number == 3
