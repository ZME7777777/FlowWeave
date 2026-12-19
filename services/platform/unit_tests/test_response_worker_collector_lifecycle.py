import asyncio
import threading
from types import SimpleNamespace

import pytest

from flowweave.bootstrap.worker import TaskWorker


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
