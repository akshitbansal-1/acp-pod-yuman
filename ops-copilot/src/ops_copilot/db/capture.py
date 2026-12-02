"""Capture owns only cursor/status state; business events belong to the workers."""


class CaptureStore:
    def __init__(self, pool):
        self.pool = pool

    async def heartbeat(self, plugin: str, mode: str):
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO capture_status(plugin,mode) VALUES(%s,%s) "
                "ON CONFLICT(plugin) DO UPDATE SET mode=excluded.mode,heartbeat_at=now()",
                (plugin, mode))

    async def received(self, plugin: str, at):
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE capture_status SET last_event_at=%s,last_error=NULL WHERE plugin=%s",
                (at, plugin))

    async def failed(self, plugin: str, error: str):
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE capture_status SET last_error=%s WHERE plugin=%s",
                               (error, plugin))

    async def healthcheck(self):
        try:
            async with self.pool.connection() as conn:
                await conn.execute("SELECT 1")
            return True, "ok"
        except Exception:
            return False, "unavailable"
