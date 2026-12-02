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

from ops_copilot import registry
from ops_copilot.config import Config
from ops_copilot.db.migrate import migrate
from ops_copilot.db.pool import open_pool
from ops_copilot.db.store import Store
from ops_copilot.profiles.sources.base import ProfileDoc

ROOT = Path(__file__).resolve().parents[2]
PAYLOADS = ROOT / "tests" / "fixtures" / "payloads"


def payload(rel: str) -> bytes:
    return (PAYLOADS / rel).read_bytes()


def seed_profile():
    path = ROOT.parent / "local/gitops-seed/apps/dummy-adserver/ops-profile.yaml"
    return yaml.safe_load(path.read_text())


def service_config(config_dir, local=False, profile=None):
    config = Config(str(config_dir), local=local)
    profile = seed_profile() if profile is None else profile
    name = profile["metadata"]["name"]
    config.profiles = {name: profile}
    config.resolved = {name: config._resolve(profile)}
    config.services = {name: {"name": name, "match": config.resolved[name].match}}
    return config


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    """Real central config with local sinks and a service-owned profile source."""
    d = tmp_path / "config"
    shutil.copytree(ROOT / "config", d)
    a = yaml.safe_load((d / "adapters.yaml").read_text())
    a["incident_platform"]["dir"] = str(tmp_path / "out" / "incidents")
    a["notifier"]["dir"] = str(tmp_path / "out" / "notifications")
    a["out_dir"] = str(tmp_path / "out")
    a["connectors"] = {}
    a["profile_sources"] = [{"name": "gitops", "type": "gitea_repo", "repo": "ops/gitops",
                             "paths": ["apps/*/ops-profile.yaml"]}]

    class SeedSource:
        def __init__(self, cfg, connector=None):
            self.name = cfg["name"]

        async def list_all(self):
            return [ProfileDoc(self.name, "apps/dummy-adserver/ops-profile.yaml", "seed-sha",
                               yaml.safe_dump(seed_profile()))]

        async def read_at(self, path, ref):
            return ProfileDoc(self.name, path, ref, yaml.safe_dump(seed_profile()))

        async def healthcheck(self):
            return True, "seed profile source"

    monkeypatch.setitem(registry.PROFILE_SOURCES, "gitea_repo", SeedSource)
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
