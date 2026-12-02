import asyncio
from collections import defaultdict

from ops_copilot.bus.base import Handler
from ops_copilot.models import Envelope


class MemoryBus:
    """In-process test transport with group offsets and replay after handler failure."""

    def __init__(self):
        self.records: list[tuple[str, str, Envelope]] = []
        self._offsets: dict[str, int] = defaultdict(int)
        self._groups: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._changed = asyncio.Condition()
        self._running = True

    async def start(self) -> None:
        self._running = True

    async def stop(self) -> None:
        async with self._changed:
            self._running = False
            self._changed.notify_all()

    async def publish(self, topic: str, key: str, envelope: Envelope) -> None:
        async with self._changed:
            self.records.append((topic, key, Envelope.from_kafka(envelope.to_kafka())))
            self._changed.notify_all()

    async def consume(self, topics: list[str], group: str, handler: Handler) -> None:
        while self._running:
            async with self._groups[group]:
                async with self._changed:
                    await self._changed.wait_for(
                        lambda: not self._running or self._offsets[group] < len(self.records))
                    if not self._running:
                        return
                    offset = self._offsets[group]
                    topic, _, envelope = self.records[offset]
                if topic in topics:
                    await handler(Envelope.from_kafka(envelope.to_kafka()))
                self._offsets[group] = offset + 1

    async def healthcheck(self) -> tuple[bool, str]:
        return self._running, "memory bus running" if self._running else "memory bus stopped"
