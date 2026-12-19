"""Compatibility alias for the shared Agent-session title service."""

import sys

from talos.modules.agent_sessions import public as _agent_sessions

sys.modules[__name__] = _agent_sessions.titles
