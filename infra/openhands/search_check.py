"""Run native search persistence and capability checks inside the fixed image."""

import asyncio
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from openhands.agent_server.session_search.lifecycle import SearchIndexLifecycle
from openhands.agent_server.session_search.models import ConversationSearchRequest
from openhands.sdk.conversation.event_store import EventLog
from openhands.sdk.event import MessageEvent
from openhands.sdk.io import LocalFileStore
from openhands.sdk.llm import Message, TextContent


async def main():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        identity = uuid4()
        log = EventLog(LocalFileStore(str(directory / identity.hex)))
        for text in ("精准定位 Straße", "second 精准定位"):
            log.append(
                MessageEvent(
                    source="user",
                    llm_message=Message(role="user", content=[TextContent(text=text)]),
                )
            )
        owner = SearchIndexLifecycle(directory, lambda: [identity], interval=0.01)
        await owner.start()
        await asyncio.sleep(0)
        await owner.worker.queue.join()
        loop = asyncio.get_running_loop()

        def query():
            scope = frozenset([identity])
            request = ConversationSearchRequest(
                conversation_ids=[identity], query="精准"
            )
            status = owner.queries.create(owner.worker.index, "probe", request, scope)
            assert status.completeness == "COMPLETE", status
            first = owner.queries.page(status.id, "probe", scope, limit=1)
            second = owner.queries.page(status.id, "probe", scope, first.next_cursor, 1)
            assert first.items[0].event_id != second.items[0].event_id
            assert second.next_cursor is None

        try:
            await loop.run_in_executor(owner.worker.executor, query)
        finally:
            await owner.close()
        restored = SearchIndexLifecycle(directory, lambda: [identity])
        await restored.start()
        await restored.close()
        print("native search index, Chinese short query, pagination and restart: PASS")


async def scale_check():
    from openhands.agent_server.session_search.backfill import PersistedLogBackfill
    from openhands.agent_server.session_search.index import SessionSearchIndex
    from openhands.agent_server.session_search.query import collect_candidates
    from openhands.agent_server.session_search.snapshot import SnapshotStore
    from threading import Event

    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        identities = [uuid4() for _ in range(576)]
        count = int(os.environ.get("SEARCH_PROBE_MESSAGES", "1"))
        if not 1 <= count <= 100:
            raise ValueError("SEARCH_PROBE_MESSAGES must be in 1..100")
        started = time.monotonic()
        for identity in identities:
            log = EventLog(LocalFileStore(str(directory / identity.hex)))
            for _ in range(count):
                log.append(
                    MessageEvent(
                        source="user",
                        llm_message=Message(
                            role="user", content=[TextContent(text="scale 精准 needle")]
                        ),
                    )
                )
        index = SessionSearchIndex(directory / "search" / "index.sqlite3")
        try:
            backfill = PersistedLogBackfill(directory)
            for identity in identities:
                while backfill(index, identity, Event()):
                    pass
            indexed = time.monotonic()
            snapshot = collect_candidates(
                index,
                ConversationSearchRequest(
                    conversation_ids=identities, query="精准", limit=100
                ),
                SnapshotStore(),
                "scale-probe",
            )
            elapsed = time.monotonic() - indexed
            assert len(snapshot.candidates) == 576 * count
            assert (
                len({(c.conversation_id, c.event_id) for c in snapshot.candidates})
                == 576 * count
            )
            print(
                f"576 conversations / {576 * count} messages: backfill_seconds={indexed - started:.3f} "
                f"warm_query_seconds={elapsed:.3f} hits={576 * count}"
            )
        finally:
            index.close()


def contention_check():
    from threading import Event
    from openhands.agent_server.conversation_service import ConversationService
    from openhands.agent_server.event_service import EventService
    from openhands.agent_server.models import StoredConversation
    from openhands.sdk.workspace import LocalWorkspace

    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        service = ConversationService(directory, max_concurrent_reads=1)
        stored = StoredConversation(
            id=uuid4(),
            title="search-contention",
            workspace=LocalWorkspace(working_dir=temporary),
        )
        event_service = EventService.for_persisted_events(stored, directory)
        event_service._read_executor = service._read_executor
        event_service._background_executor = service._background_executor
        entered, release_background = Event(), Event()

        async def exercise():
            async with service:
                event_service._read_executor = service._read_executor
                event_service._background_executor = service._background_executor

                def read(identity):
                    if identity == "blocked":
                        entered.set()
                        assert release_background.wait(3)
                    return None

                event_service._get_event_sync = read
                background = asyncio.create_task(
                    event_service.batch_get_events(["blocked"] * 100)
                )
                try:
                    assert await asyncio.to_thread(entered.wait, 1)
                    assert (
                        await asyncio.wait_for(event_service.get_event("formal"), 1)
                        is None
                    )
                    assert not background.done()
                finally:
                    release_background.set()
                    await background

        asyncio.run(exercise())
        print("search background executor leaves formal read slot available: PASS")


if __name__ == "__main__":
    asyncio.run(main())
    asyncio.run(scale_check())
    contention_check()
