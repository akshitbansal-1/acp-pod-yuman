"""Async pool lifecycle: https://www.psycopg.org/psycopg3/docs/advanced/pool.html."""
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


async def open_pool(database_url: str) -> AsyncConnectionPool:
    pool = AsyncConnectionPool(
        database_url, open=False, min_size=1, max_size=8,
        kwargs={"row_factory": dict_row}, timeout=10,
    )
    await pool.open(wait=True)
    return pool
