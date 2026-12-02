from types import SimpleNamespace
from unittest.mock import Mock

from flowweave.modules.agent_workspaces.application import git_settings
from flowweave.modules.agent_workspaces.application.git_credential_scope import GitCredentialScope
from flowweave.modules.credentials.application import git_credentials


def test_repository_binding_takes_precedence_and_conflicts_fail_closed(monkeypatch):
    repository = GitCredentialScope.parse("https://example.com/team/repo.git")
    host = GitCredentialScope.parse("https://example.com")
    host_binding = git_credentials.GitCredentialBinding(host, "host-id")
    repo_binding = git_credentials.GitCredentialBinding(repository, "repo-id")
    resolve = Mock(return_value=None)
    monkeypatch.setattr(git_credentials, "resolve_git_credential", resolve)
    session = Mock()

    assert (
        git_credentials.resolve_bound_git_credential(
            session, bindings=[host_binding, repo_binding], repository=repository
        )
        is None
    )
    resolve.assert_called_once_with(
        session,
        credential_id="repo-id",
        binding=repository,
        repository=repository,
        token_username="git",
    )
    resolve.reset_mock()

    assert (
        git_credentials.resolve_bound_git_credential(
            session, bindings=[host_binding, repo_binding, repo_binding], repository=repository
        )
        is None
    )
    resolve.assert_not_called()


def test_resolver_filters_by_current_owner_before_decrypting(monkeypatch):
    monkeypatch.setattr(git_credentials, "current_user_id", lambda: "current-user")
    decrypt = Mock()
    monkeypatch.setattr(git_credentials, "decrypt_secret", decrypt)
    session = Mock()
    session.scalar.return_value = None
    scope = GitCredentialScope.parse("https://example.com/team/repo.git")

    assert (
        git_credentials.resolve_git_credential(
            session, credential_id="other-id", binding=scope, repository=scope
        )
        is None
    )

    statement = session.scalar.call_args.args[0].compile()
    assert "website_credentials.owner_user_id =" in str(statement)
    assert set(statement.params.values()) == {"current-user", "other-id"}
    decrypt.assert_not_called()


def test_resolver_checks_credential_scope_again_after_rotation(monkeypatch):
    monkeypatch.setattr(git_credentials, "current_user_id", lambda: "current-user")
    decrypt = Mock(return_value="test-token")
    monkeypatch.setattr(git_credentials, "decrypt_secret", decrypt)
    session = Mock()
    credential = SimpleNamespace(
        auth_type="TOKEN", target_host="example.com", target_path="/", encrypted_secret=b"test"
    )
    session.scalar.return_value = credential
    scope = GitCredentialScope.parse("https://example.com/team/repo.git")

    def resolve():
        return git_credentials.resolve_git_credential(
            session, credential_id="credential", binding=scope, repository=scope
        )

    assert resolve() == ("git", "test-token")
    decrypt.reset_mock()
    credential.target_path = "/team/another.git"
    assert resolve() is None
    decrypt.assert_not_called()


def test_synchronize_git_credentials_projects_only_current_user_bindings(monkeypatch, tmp_path):
    monkeypatch.setattr(
        git_settings,
        "list_git_credentials",
        lambda _db, _workspace_id: [
            {
                "id": "binding",
                "repository_url": "https://gitlab.example.com/team/repo.git",
                "credential_id": "credential",
                "token_username": "git",
            }
        ],
    )
    monkeypatch.setattr(
        git_settings,
        "resolve_credentials_for_agent",
        lambda _db, _ids: (
            {"TOKEN": "secret"},
            "",
            [{"id": "credential", "environment_names": {"token": "TOKEN"}}],
        ),
    )

    handle = Mock()
    project_root = tmp_path
    root = project_root / "users" / "current-user"
    root.mkdir(parents=True)
    monkeypatch.setattr(
        "flowweave.modules.agent_workspaces.application.service.agent_workspace_record_path",
        lambda _db, _workspace_id: project_root,
    )
    write = Mock()
    monkeypatch.setattr(git_settings, "_write_managed_file", write)
    monkeypatch.setattr(git_settings, "current_user_id", lambda: "current-user")
    runtime = Mock()
    monkeypatch.setattr(git_settings, "get_runtime", lambda: runtime)

    git_settings.synchronize_git_credentials(Mock(), "workspace", handle)

    assert write.call_count == 1
    runtime.workspace_git_identity.assert_called_once_with(
        handle, credential_file=str(root / ".flowweave-git-credentials")
    )
