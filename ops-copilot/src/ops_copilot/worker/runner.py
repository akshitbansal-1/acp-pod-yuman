import asyncio
import logging

from ..db.jobs import Jobs

log = logging.getLogger(__name__)


class Runner:
    def __init__(self, store, handlers: dict, worker_id: str, concurrency: int = 4,
                 lease_s: int = 180):
        self.jobs, self.handlers = Jobs(store), handlers
        self.worker_id, self.concurrency, self.lease_s = worker_id, concurrency, lease_s
        self._tasks: set[asyncio.Task] = set()
        self._loop: asyncio.Task | None = None

    def start(self) -> None:
        self._loop = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._loop:
            self._loop.cancel()
            await asyncio.gather(self._loop, return_exceptions=True)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        # Keep leases durable: another process may reclaim after expiry.

    async def _run(self) -> None:
        while True:
            try:
                slots = self.concurrency - len(self._tasks)
                if slots:
                    for job in await self.jobs.claim(self.worker_id, slots, self.lease_s):
                        task = asyncio.create_task(self._execute(job))
                        self._tasks.add(task)
                        task.add_done_callback(self._tasks.discard)
            except Exception as exc:
                log.error("job polling failed: %s", type(exc).__name__)
                await asyncio.sleep(1)
            await asyncio.sleep(0.25)

    async def run_once(self) -> int:
        jobs = await self.jobs.claim(self.worker_id, self.concurrency, self.lease_s)
        await asyncio.gather(*(self._execute(job) for job in jobs))
        return len(jobs)

    async def _execute(self, job: dict) -> None:
        log.info("job claimed worker_id=%s kind=%s job=%s attempt=%s", self.worker_id,
                 job["kind"], job["id"], job["attempts"])
        renewal = asyncio.create_task(self._renew(job, asyncio.current_task()))
        try:
            await self.handlers[job["kind"]](job)
            await self.jobs.mark_done(job, self.worker_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # No request payloads, connection strings or exception messages in worker logs.
            log.error("job failed worker_id=%s job=%s error=%s", self.worker_id,
                      job["id"], type(exc).__name__)
            await self.jobs.retry(job, self.worker_id, type(exc).__name__)
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)

    async def _renew(self, job: dict, task: asyncio.Task) -> None:
        while True:
            await asyncio.sleep(min(30, self.lease_s / 3))
            if not await self.jobs.renew(job, self.worker_id, self.lease_s):
                task.cancel()
                return
