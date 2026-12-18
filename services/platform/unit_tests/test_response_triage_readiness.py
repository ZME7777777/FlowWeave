import pytest

from flowweave.modules.response_spaces.application.triage_readiness import disposition


@pytest.mark.parametrize(
    "status",
    [
        "running",
        "starting",
        "executing",
        "stopping",
        "paused",
        "waiting_for_user_input",
        "waiting_for_confirmation",
    ],
)
def test_active_or_user_controlled_native_state_never_continues(status):
    assert disposition({"execution_status": status, "ready": True}, batch_completed=True) == "WAIT"


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"ready": True},
        {"execution_status": "unknown"},
        {"execution_status": "idle", "ready": False},
    ],
)
def test_unknown_readiness_does_not_release_fence(value):
    assert disposition(value, batch_completed=True) == "WAIT"


def test_finished_requires_new_segment_and_incomplete_requires_review():
    assert disposition({"execution_status": "finished"}, batch_completed=True) == "SEAL"
    assert disposition({"execution_status": "finished"}, batch_completed=False) == "NEEDS_REVIEW"


def test_idle_is_reusable_only_after_business_completion():
    assert (
        disposition({"execution_status": "idle", "ready": True}, batch_completed=True) == "CONTINUE"
    )
    assert (
        disposition({"execution_status": "idle", "ready": True}, batch_completed=False)
        == "NEEDS_REVIEW"
    )
