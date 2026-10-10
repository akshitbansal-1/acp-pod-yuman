import asyncio
from datetime import UTC, datetime

from .models import TickEvent


async def run_scheduler(queue, interval_s: int) -> None:
    while True:
        await asyncio.sleep(interval_s)
        queue.put(None, TickEvent(at=datetime.now(UTC)))
