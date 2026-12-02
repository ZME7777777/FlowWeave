import pytest

from flowweave.modules.agent_workspaces.application.git_credential_scope import GitCredentialScope


@pytest.mark.parametrize(
    "url",
    [
        "https://git@example.com/team/repo.git",
        "https://example.com/team/../repo.git",
        "https://example.com/team/%2e%2e/repo.git",
        "https://example.com/team/repo.git?query",
        "https://example.com/team/repo.git#fragment",
    ],
)
def test_rejects_unsafe_git_urls(url: str) -> None:
    with pytest.raises(ValueError):
        GitCredentialScope.parse(url)


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://EXAMPLE.com:443/team/repo.git", True),
        ("https://sub.example.com/team/repo.git", False),
        ("https://example.com:8443/team/repo.git", False),
        ("https://example.com/team/repo.git-other", False),
        ("https://example.com/", False),
    ],
)
def test_matches_exact_repository(url: str, allowed: bool) -> None:
    binding = GitCredentialScope.parse("https://example.com/team/repo.git")
    assert binding.allows(GitCredentialScope.parse(url)) is allowed


def test_host_binding_requires_repository_path() -> None:
    binding = GitCredentialScope.parse("https://example.com/")
    assert binding.allows(GitCredentialScope.parse("https://example.com/team/repo.git"))
    assert not binding.allows(binding)


def test_server_binding_allows_any_repository_on_same_origin() -> None:
    binding = GitCredentialScope.parse("http://gitlab.inzwc.com")
    assert binding.allows(GitCredentialScope.parse("http://gitlab.inzwc.com/group/repo.git"))
    assert not binding.allows(GitCredentialScope.parse("https://gitlab.inzwc.com/group/repo.git"))


def test_http_binding_never_matches_https_repository() -> None:
    binding = GitCredentialScope.parse("http://example.com/team/repo.git")
    assert binding.allows(GitCredentialScope.parse("http://example.com/team/repo.git"))
    assert not binding.allows(GitCredentialScope.parse("https://example.com/team/repo.git"))
