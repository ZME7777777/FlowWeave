"""Response observation must not consume native dispatch capacity."""

from types import SimpleNamespace

from flowweave.bootstrap.worker import _DELIVERY_TASK_TYPES, _POLL_TASK_TYPES, TaskWorker
from flowweave.modules.users.application.security import current_user_id


def test_response_polls_use_existing_isolated_pool_and_tenant():
    worker = object.__new__(TaskWorker)
    database = SimpleNamespace(poll_sessions=object())
    worker.container = SimpleNamespace(
        database=database,
        poll_executor=object(),
        poll_io_slots=object(),
    )
    for kind in ("POLL_RESPONSE_HANDLER", "POLL_RESPONSE_TRIAGE"):
        task = SimpleNamespace(task_type=kind, owner_user_id="response-owner")
        assert kind in _POLL_TASK_TYPES
        assert kind not in _DELIVERY_TASK_TYPES
        executor, slots, sessions = worker._task_execution_resources(task)
        assert executor is worker.container.poll_executor
        assert slots is worker.container.poll_io_slots
        assert sessions is database.poll_sessions
        with worker._task_tenant_context(task):
            assert current_user_id() == "response-owner"


def test_handler_coverage_remains_complete_and_lane_sets_do_not_overlap():
    from flowweave.bootstrap.settings import Settings
    from flowweave.bootstrap.worker import _ALL_TASK_TYPES
    from flowweave.modules.tasks.application.handlers import HANDLERS

    for concurrency in (1, 2, 3, 4, 8):
        worker = object.__new__(TaskWorker)
        worker.container = SimpleNamespace(
            settings=Settings(worker_concurrency=concurrency, runtime_poll_worker_concurrency=1)
        )
        lanes = worker._lane_specs()
        assert sum(slots for _, _, slots in lanes) == concurrency
        covered = set()
        for _, kinds, _ in lanes:
            assert not covered.intersection(kinds)
            covered.update(kinds)
        assert covered == set(_ALL_TASK_TYPES) == set(HANDLERS)


def test_finished_handler_dispatch_is_permanent_but_runtime_outage_is_not():
    from flowweave.bootstrap.worker import _is_permanent_task_failure
    from flowweave.shared.errors import DomainError

    task = SimpleNamespace(task_type="DISPATCH_RESPONSE_HANDLER")
    assert _is_permanent_task_failure(
        task,
        DomainError(
            "RESPONSE_HANDLER_CONVERSATION_FINISHED",
            "finished",
            409,
        ),
    )
    assert not _is_permanent_task_failure(
        task,
        DomainError(
            "RESPONSE_RUNTIME_NOT_READY",
            "temporarily unavailable",
            503,
        ),
    )
