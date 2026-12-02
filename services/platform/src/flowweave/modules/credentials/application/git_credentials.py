"""Resolve an explicitly bound Git credential inside a trusted user context."""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowweave.modules.agent_workspaces.application.git_credential_scope import GitCredentialScope
from flowweave.modules.credentials.infrastructure.models import WebsiteCredential
from flowweave.modules.users.application.security import current_user_id
from flowweave.shared.credentials_crypto import decrypt_secret


@dataclass(frozen=True, slots=True)
class GitCredentialBinding:
    scope: GitCredentialScope
    credential_id: str
    token_username: str = "git"


def resolve_bound_git_credential(
    db: Session,
    *,
    bindings: Iterable[GitCredentialBinding],
    repository: GitCredentialScope,
) -> tuple[str, str] | None:
    """Select from bindings already loaded for the authenticated workspace owner."""
    matches = [binding for binding in bindings if binding.scope.allows(repository)]
    exact = [binding for binding in matches if binding.scope.path]
    candidates = exact or matches
    if len(candidates) != 1:
        return None
    binding = candidates[0]
    return resolve_git_credential(
        db,
        credential_id=binding.credential_id,
        binding=binding.scope,
        repository=repository,
        token_username=binding.token_username,
    )


def resolve_git_credential(
    db: Session,
    *,
    credential_id: str,
    binding: GitCredentialScope,
    repository: GitCredentialScope,
    token_username: str = "git",
) -> tuple[str, str] | None:
    """Only trusted server-side bindings may be supplied; never expose this as public CRUD."""
    user_id = current_user_id()
    if not binding.allows(repository):
        return None
    credential = db.scalar(
        select(WebsiteCredential).where(
            WebsiteCredential.id == credential_id,
            WebsiteCredential.owner_user_id == user_id,
        )
    )
    if credential is None or credential.auth_type not in {"TOKEN", "USERNAME_PASSWORD"}:
        return None
    try:
        scope = GitCredentialScope.parse(
            f"https://{credential.target_host}{credential.target_path}"
        )
    except ValueError:
        return None
    if not scope.allows(repository):
        return None
    username = (
        decrypt_secret(credential.encrypted_username)
        if credential.auth_type == "USERNAME_PASSWORD" and credential.encrypted_username
        else token_username
        if credential.auth_type == "TOKEN"
        else ""
    )
    password = decrypt_secret(credential.encrypted_secret)
    if not username or not password or any(char in username + password for char in "\r\n\0"):
        return None
    return username, password
