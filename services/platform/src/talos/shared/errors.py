"""Compatibility exports; new code imports from :mod:`talos.shared.domain`."""

from talos.shared.domain.errors import DomainError, conflict, illegal, not_found

__all__ = ("DomainError", "conflict", "illegal", "not_found")
