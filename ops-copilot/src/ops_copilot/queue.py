import asyncio
import logging

log = logging.getLogger(__name__)


class EventQueue:
    """In-process asyncio queue with N workers. handler(event_id, event) must not raise."""

    def __init__(self, handler, workers: int = 4):
        self.handler = handler
        self.n = workers
        self.q: asyncio.Queue = asyncio.Queue()
        self.tasks: list[asyncio.Task] = []

    def start(self) -> None:
        self.tasks = [asyncio.create_task(self._worker()) for _ in range(self.n)]

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def put(self, event_id: str | None, event) -> None:
        self.q.put_nowait((event_id, event))

    async def join(self) -> None:
        await self.q.join()

    async def _worker(self) -> None:
        while True:
            event_id, event = await self.q.get()
            try:
                await self.handler(event_id, event)
            except Exception:
                log.exception("handler failed for event %s", event_id)
            finally:
                self.q.task_done()
