"""Global, provider-independent model capability defaults.

A model name identifies the same model behind every provider, so capability
facts are keyed by name only.  Explicit overrides live in ``model_capabilities``;
this module owns the name-based default used when no override exists.
"""

from __future__ import annotations

import re

# Product default for DeepSeek names (including provider-qualified names).
# A global override takes precedence for any model.
_TEXT_ONLY = re.compile(r"(^|[/:._-])deepseek", re.IGNORECASE)


def default_supports_vision(model_name: str) -> bool:
    return _TEXT_ONLY.search(model_name) is None


__all__ = ("default_supports_vision",)
