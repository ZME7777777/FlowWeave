"""Background task wiring must preserve native dispatch identity and tenant."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from flowweave.modules.tasks.application.handlers import HANDLERS
from flowweave.modules.tasks.application.service import Lease, TaskDeferred
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize("code", ["RESPONSE_RUNTIME_NOT_READY", "RESPONSE_SPACE_PAUSED"])
def test_unready_dispatch_defers_without_spending_failure_budget(code):
    db = Mock()
    lease = Lease("task", "worker", 1)
    with patch(
        "flowweave.modules.response_spaces.application.triage_dispatch.dispatch_initial_batch",
        side_effect=DomainError(code, "waiting", 409),
    ) as dispatch:
        with pytest.raises(TaskDeferred) as waiting:
            HANDLERS["DISPATCH_RESPONSE_TRIAGE"](db, "batch-a", {}, lease)
    assert waiting.value.delay_seconds == 15
    dispatch.assert_called_once_with(db, "batch-a")


def test_invalid_configuration_remains_a_failure():
    with patch(
        "flowweave.modules.response_spaces.application.triage_dispatch.dispatch_initial_batch",
        side_effect=DomainError("RESPONSE_BATCH_CONFIGURATION_UNKNOWN", "invalid", 409),
    ):
        with pytest.raises(DomainError):
            HANDLERS["DISPATCH_RESPONSE_TRIAGE"](Mock(), "batch-a", {}, Lease("task", "worker", 1))


def test_worker_uses_task_owner_context():
    from flowweave.bootstrap.worker import TaskWorker
    from flowweave.modules.users.application.security import current_user_id

    task = SimpleNamespace(task_type="DISPATCH_RESPONSE_TRIAGE", owner_user_id="response-owner")
    with TaskWorker._task_tenant_context(task):
        assert current_user_id() == "response-owner"
