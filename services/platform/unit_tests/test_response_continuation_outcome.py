import pytest

from flowweave.modules.response_spaces.application.continuation_outcome import continuation_action
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize(
    "status,expected",
    [
        (None, "PREPARE"),
        ({"phase": "FAILED"}, "RETRY_PREAPPEND"),
        ({"phase": "DELIVERED", "event_id": "native-event"}, "ADOPT"),
        ({"phase": "DELIVERED"}, "WAIT"),
        ({"phase": "DELIVERED", "event_id": ""}, "WAIT"),
        ({"phase": "PREPARING"}, "WAIT"),
        ({"phase": "DISPATCHING"}, "WAIT"),
        ({"phase": "AMBIGUOUS"}, "WAIT"),
    ],
)
def test_unknown_native_append_never_retries(status, expected):
    assert continuation_action(status) == expected


@pytest.mark.parametrize("status", [{"phase": "CANCELLED"}, {"phase": "other"}, {}])
def test_cancelled_or_invalid_requires_explicit_recovery(status):
    with pytest.raises(DomainError):
        continuation_action(status)
