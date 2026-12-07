from unittest.mock import Mock

import pytest

from flowweave.modules.agent_workspaces.application import git_settings
from flowweave.shared.errors import DomainError


def test_synchronize_git_credentials_writes_only_current_user_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(
        git_settings,
        "list_git_credentials",
        lambda _db, _workspace_id: [
            {
                "id": "binding",
                "repository_url": "https://gitlab.example.com/team/repo.git",
                "has_token": True,
            }
        ],
    )
    record = Mock(encrypted_token=b"encrypted")
    monkeypatch.setattr(git_settings, "decrypt_secret", lambda _value: "secret")
    project_root = tmp_path
    user_root = project_root / "users" / "current-user"
    user_root.mkdir(parents=True)
    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.agent_workspace_record_path",
        lambda _db, _workspace_id: project_root,
    )
    monkeypatch.setattr(git_settings, "current_user_id", lambda: "current-user")
    runtime = Mock()
    monkeypatch.setattr(git_settings, "get_runtime", lambda: runtime)
    db = Mock()
    db.get.return_value = record
    handle = Mock(workspace_root="/runtime/workspace/project/users/current-user")

    git_settings.synchronize_git_credentials(db, "workspace", handle)

    credentials = user_root / ".flowweave-git-credentials"
    assert credentials.read_text() == "https://git:secret@gitlab.example.com/team/repo.git\n"
    assert credentials.stat().st_mode & 0o777 == 0o600
    runtime_path = "/runtime/workspace/project/users/current-user/.flowweave-git-credentials"
    runtime.workspace_git_identity.assert_called_once_with(handle, credential_file=runtime_path)


def test_managed_git_credentials_reject_symlink(tmp_path):
    target = tmp_path / "target"
    target.write_text("original")
    credentials = tmp_path / ".flowweave-git-credentials"
    credentials.symlink_to(target)

    with pytest.raises(DomainError, match="路径不安全"):
        git_settings._write_managed_file(credentials, "replacement")


def test_git_credential_projection_marks_token_as_boolean(monkeypatch):
    item = Mock(id="binding", repository_url="http://gitlab.example")
    db = Mock()
    db.scalars.return_value = [item]
    monkeypatch.setattr(git_settings, "_workspace", lambda _db, _workspace_id: Mock())

    credentials = git_settings.list_git_credentials(db, "workspace")

    assert credentials == [
        {"id": "binding", "repository_url": "http://gitlab.example", "has_token": True}
    ]


def test_apply_git_credentials_does_not_block_conversation(monkeypatch):
    monkeypatch.setattr(
        git_settings,
        "synchronize_git_credentials",
        Mock(side_effect=DomainError("AGENT_GIT_CREDENTIALS_UNAVAILABLE", "unavailable", 503)),
    )

    git_settings.apply_git_credentials(Mock(), "workspace", Mock(runtime_resource_name="runtime"))


def test_replace_git_credentials_persists_before_best_effort_sync(monkeypatch):
    workspace = Mock(id="workspace")
    monkeypatch.setattr(git_settings, "_workspace", lambda _db, _workspace_id: workspace)
    monkeypatch.setattr(git_settings, "_normalized_repository_url", lambda value: value)
    monkeypatch.setattr(git_settings, "encrypt_secret", lambda value: value.encode())
    monkeypatch.setattr(git_settings, "list_git_credentials", lambda _db, _workspace_id: [])
    sync = Mock()
    monkeypatch.setattr(git_settings, "apply_git_credentials", sync)
    monkeypatch.setattr(git_settings, "_workspace_handle", lambda _db, _workspace_id: Mock())
    db = Mock()
    existing = Mock()
    existing.all.return_value = []
    db.scalars.side_effect = [[], existing]

    git_settings.replace_git_credentials(
        db, "workspace", [git_settings.GitCredentialBindingWrite("http://gitlab.example", "token")]
    )

    assert db.add.called
    sync.assert_called_once()


def test_conversation_credential_sync_survives_git_projection_failure(monkeypatch):
    from flowweave.modules.agent_sessions.application import credential_sync

    values = {"AUTH_TOKEN": "value"}
    summaries = [{"id": "credential", "environment_names": {"token": "AUTH_TOKEN"}}]
    monkeypatch.setattr(
        credential_sync,
        "resolve_credentials_for_agent",
        lambda _db, _ids: (values, "", summaries),
    )
    monkeypatch.setattr(credential_sync.git_settings, "apply_git_credentials", Mock())
    monkeypatch.setattr(credential_sync, "credential_secret_descriptions", lambda _summaries: {})
    monkeypatch.setattr(credential_sync, "_record_versions", Mock())
    monkeypatch.setattr(credential_sync, "list_credential_sync_state", lambda _db, _binding: {})
    runtime = Mock()
    binding = Mock(workspace_id="workspace")
    handle = Mock()
    db = Mock()

    credential_sync.synchronize_credentials(db, binding, handle, runtime, ("credential",))

    runtime.update_conversation_secrets.assert_called_once_with(handle, values, descriptions={})
    credential_sync.git_settings.apply_git_credentials.assert_called_once_with(
        db, "workspace", handle
    )
