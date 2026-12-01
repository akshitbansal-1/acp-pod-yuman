import json
import os
import shutil
import uuid
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
import yaml
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ops_copilot.db.migrate import migrate
from ops_copilot.db.pool import open_pool
from ops_copilot.db.store import Store

ROOT = Path(__file__).resolve().parents[2]
PAYLOADS = ROOT / "tests" / "fixtures" / "payloads"


def payload(rel: str) -> bytes:
    return (PAYLOADS / rel).read_bytes()


@pytest.fixture
def config_dir(tmp_path):
    """Copy of the real config with sink dirs redirected into tmp_path."""
    d = tmp_path / "config"
    shutil.copytree(ROOT / "config", d)
    a = yaml.safe_load((d / "adapters.yaml").read_text())
    a["incident_platform"]["dir"] = str(tmp_path / "out" / "incidents")
    a["notifier"]["dir"] = str(tmp_path / "out" / "notifications")
    a["out_dir"] = str(tmp_path / "out")
    a["connectors"] = {}
    (d / "adapters.yaml").write_text(yaml.safe_dump(a))
    return d


@pytest.fixture
def out_dir(tmp_path):
    return tmp_path / "out"


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text().splitlines()]


@pytest_asyncio.fixture
async def database_url():
    base = os.environ.get(
        "OPS_TEST_DATABASE_URL", "postgresql://ops_test:ops_test@127.0.0.1:55432/ops_test")
    schema = "test_" + uuid.uuid4().hex
    async with await psycopg.AsyncConnection.connect(base, autocommit=True) as conn:
        await conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        url = make_conninfo(base, options=f"-csearch_path={schema}")
        try:
            await migrate(url)
            yield url
        finally:
            await conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest_asyncio.fixture
async def pg_store(database_url):
    pool = await open_pool(database_url)
    try:
        yield Store(pool)
    finally:
        await pool.close()
