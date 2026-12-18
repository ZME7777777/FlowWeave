import httpx
import pytest

from flowweave.modules.response_spaces.infrastructure.cli_http_delivery import CliHttpDelivery

SPACE = "00000000-0000-0000-0000-000000000001"


def test_posts_to_fixed_space_and_preserves_authentication():
    def handle(request):
        assert (
            str(request.url)
            == f"https://platform.test/api/v1/response-spaces/{SPACE}/events/cli-intake"
        )
        assert request.headers["authorization"] == "Bearer test-credential"
        return httpx.Response(
            202, json={"accepted": True, "event_id": "stored-event", "space_id": SPACE}
        )

    with httpx.Client(
        base_url="https://platform.test/api/v1/",
        headers={"Authorization": "Bearer test-credential"},
        transport=httpx.MockTransport(handle),
    ) as client:
        result = CliHttpDelivery(client, SPACE)({"space_id": "untrusted", "message_id": "om_test"})
    assert result["event_id"] == "stored-event"


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"accepted": True},
        {"accepted": True, "event_id": "stored-event", "space_id": "other-space"},
    ],
)
def test_rejects_unbound_acknowledgements(body):
    with httpx.Client(
        base_url="https://platform.test/api/v1/",
        transport=httpx.MockTransport(lambda request: httpx.Response(202, json=body)),
    ) as client:
        with pytest.raises(ValueError):
            CliHttpDelivery(client, SPACE)({"message_id": "om_test"})


def test_does_not_follow_redirect_even_if_client_enables_it():
    calls = []

    def handle(request):
        calls.append(str(request.url))
        return httpx.Response(307, headers={"Location": "https://other.test/steal"})

    with httpx.Client(
        base_url="https://platform.test/api/v1/",
        follow_redirects=True,
        transport=httpx.MockTransport(handle),
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            CliHttpDelivery(client, SPACE)({"message_id": "om_test"})
    assert len(calls) == 1


@pytest.mark.parametrize("event_id", ["", "   ", None, 123])
def test_success_without_committed_event_identity_is_rejected(event_id):
    def handler(request):
        return httpx.Response(
            202,
            json={
                "accepted": True,
                "space_id": SPACE,
                "event_id": event_id,
            },
        )

    with httpx.Client(
        base_url="https://platform.test/api/v1/", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(ValueError):
            CliHttpDelivery(client, SPACE)({"message_id": "source-message"})
