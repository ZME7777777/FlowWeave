"""Exact Git-server origin scope for managed Git HTTP(S) credentials."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_PATH_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")


@dataclass(frozen=True, slots=True)
class GitCredentialScope:
    scheme: str
    host: str
    port: int
    path: str

    @classmethod
    def parse(cls, url: str) -> GitCredentialScope:
        if (
            not (url.startswith("https://") or url.startswith("http://"))
            or any(character.isspace() or ord(character) < 32 for character in url)
            or any(character in url for character in "?#\\")
        ):
            raise ValueError("Expected a plain HTTP(S) Git URL")
        target = urlsplit(url)
        host = target.hostname or ""
        port = target.port if target.port is not None else (443 if target.scheme == "https" else 80)
        if (
            not _HOST.fullmatch(host)
            or not 1 <= port <= 65535
            or target.username is not None
            or target.password is not None
        ):
            raise ValueError("Invalid Git credential origin")
        path = target.path.removeprefix("/")
        if path and any(
            component in {".", ".."} or not _PATH_COMPONENT.fullmatch(component)
            for component in path.split("/")
        ):
            raise ValueError("Invalid Git repository path")
        return cls(target.scheme, host, port, path)

    def allows(self, repository: GitCredentialScope) -> bool:
        return (
            self.scheme == repository.scheme
            and bool(repository.path)
            and self.host == repository.host
            and self.port == repository.port
            and (not self.path or self.path == repository.path)
        )
