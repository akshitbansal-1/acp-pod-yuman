"""Notification records and observable, idempotent file delivery after commit."""
import asyncio
import uuid

from .store import Store


class NotificationStore:
    def __init__(self, store: Store, mirror=None):
        self.store, self.adapter = store, mirror

    async def send(self, title: str, markdown: str, severity: str,
                   notification_id: str | None = None) -> str:
        nid = notification_id or uuid.uuid4().hex
        await self.store._exec(
            "INSERT INTO notifications(id,title,severity,markdown) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT(id) DO NOTHING", (nid, title, severity, markdown))
        if self.store._connection is None:
            await self.deliver(nid)
        return nid

    async def deliver(self, notification_id: str) -> None:
        if self.adapter is None:
            return
        error = None
        async with self.store.pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(682741903)")
            bound = Store(self.store.pool, conn)
            rows = await bound._exec("SELECT * FROM notifications ORDER BY created_at,id")
            try:
                await asyncio.to_thread(self.adapter.mirror, rows)
            except Exception as exc:
                error = type(exc).__name__
                await bound._exec(
                    "UPDATE notifications SET delivery_error=%s WHERE id=%s",
                    (error, notification_id))
            else:
                await bound._exec(
                    "UPDATE notifications SET delivered_at=now(),delivery_error=NULL WHERE id=%s",
                    (notification_id,))
        if error:
            raise RuntimeError("notification mirror failed") from None
