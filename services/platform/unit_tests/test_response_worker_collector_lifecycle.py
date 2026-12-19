import asyncio
import threading
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from flowweave.bootstrap.worker import TaskWorker


@pytest.fixture(autouse=True)
def worker_adapter_contexts(monkeypatch):
    monkeypatch.setattr(
        TaskWorker, "_contexts", lambda self: tuple(nullcontext() for _ in range(6))
    )


@pytest.mark.asyncio
async def test_worker_stop_signals_and_drains_separate_collector_thread():
    started = threading.Event()
    stopped = threading.Event()
    loop_thread = threading.get_ident()

    def collect(stop):
        assert threading.get_ident() != loop_thread
        started.set()
        assert stop.wait(3)
        stopped.set()

    worker = TaskWorker(
        SimpleNamespace(settings=SimpleNamespace(worker_id="audit")), collector_runner=collect
    )
    task = asyncio.create_task(worker._run_response_collector())
    assert await asyncio.to_thread(started.wait, 2)
    worker.stop()
    await asyncio.wait_for(task, 3)
    assert stopped.is_set()
    assert worker._stopping.is_set()


@pytest.mark.asyncio
async def test_cancellation_waits_for_collector_to_observe_stop_before_return():
    started = threading.Event()
    drained = threading.Event()

    def collect(stop):
        started.set()
        assert stop.wait(3)
        drained.set()

    worker = TaskWorker(
        SimpleNamespace(settings=SimpleNamespace(worker_id="audit")), collector_runner=collect
    )
    task = asyncio.create_task(worker._run_response_collector())
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 3)
    assert drained.is_set()


@pytest.mark.asyncio
async def test_no_authorized_source_means_no_collection():
    worker = TaskWorker(SimpleNamespace(settings=SimpleNamespace(worker_id="audit")))
    await worker._run_response_collector()
    assert not worker._collector_stopping.is_set()


@pytest.mark.asyncio
async def test_collector_failure_is_observed_without_restarting_or_logging_private_error(caplog):
    from unittest.mock import Mock

    metrics = Mock()
    runner = Mock()
    worker = TaskWorker(
        SimpleNamespace(settings=SimpleNamespace(worker_id="audit"), metrics=metrics),
        collector_runner=runner,
    )

    async def fail():
        raise RuntimeError("private source details")

    task = asyncio.create_task(fail())
    await asyncio.wait({task})
    worker._observe_response_collector(task)
    metrics.gauge.assert_called_once_with("flowweave_response_collector_failed", 1)
    assert "private source details" not in caplog.text
    assert "Response collector failed" in caplog.text
    runner.assert_not_called()
    assert not worker._stopping.is_set()


@pytest.mark.asyncio
async def test_disabled_collector_exit_is_not_failure():
    from unittest.mock import Mock

    metrics = Mock()
    worker = TaskWorker(
        SimpleNamespace(settings=SimpleNamespace(worker_id="audit"), metrics=metrics)
    )
    task = asyncio.create_task(worker._run_response_collector())
    await task
    worker._observe_response_collector(task)
    metrics.gauge.assert_not_called()


@pytest.mark.asyncio
async def test_collector_binds_worker_adapters_inside_its_execution_thread(monkeypatch):
    from contextlib import contextmanager
    from contextvars import ContextVar

    bound = ContextVar("response_test_adapters", default=False)
    order = []

    @contextmanager
    def adapters():
        token = bound.set(True)
        order.append("entered")
        try:
            yield
        finally:
            bound.reset(token)
            order.append("released")

    monkeypatch.setattr(
        TaskWorker,
        "_contexts",
        lambda self: (
            adapters(),
            *(nullcontext() for _ in range(5)),
        ),
    )

    def collect(stop):
        assert bound.get()
        order.append("delivery")

    worker = TaskWorker(
        SimpleNamespace(settings=SimpleNamespace(worker_id="audit")),
        collector_runner=collect,
    )
    await worker._run_response_collector()
    assert order == ["entered", "delivery", "released"]
    assert not bound.get()
