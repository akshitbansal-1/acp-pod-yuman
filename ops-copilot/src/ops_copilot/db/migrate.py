"""Apply each numbered SQL migration once, in a transaction.

Transaction contexts: https://www.psycopg.org/psycopg3/docs/basic/transactions.html
"""
import asyncio
import os
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).with_name("migrations")


async def migrate(database_url: str) -> None:
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        # Concurrent initContainers serialize schema setup, including first creation.
        await conn.execute("SELECT pg_advisory_xact_lock(682741901)")
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                           "(version text PRIMARY KEY, "
                           "applied_at timestamptz NOT NULL DEFAULT now())")
        for path in sorted(MIGRATIONS.glob("[0-9]*.sql")):
            cursor = await conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version=%s", (path.name,))
            if await cursor.fetchone():
                continue
            await conn.execute(path.read_text())
            await conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (path.name,))


if __name__ == "__main__":
    asyncio.run(migrate(os.environ["OPS_DATABASE_URL"]))
