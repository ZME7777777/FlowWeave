"""Run native search persistence and capability checks inside the fixed image."""

import asyncio
import tempfile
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


if __name__ == "__main__":
    asyncio.run(main())
