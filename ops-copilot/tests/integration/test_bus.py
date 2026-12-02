"""Kafka API integration against the same pinned Redpanda image as the lab.

https://docs.redpanda.com/labs/docker-compose/single-broker/
"""

import asyncio
import os
import socket
import subprocess
import time
import uuid
from contextlib import suppress
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg.types.json import Jsonb

from ops_copilot.bus.kafka import KafkaBus
from ops_copilot.models import Envelope

pytestmark = pytest.mark.integration
DOCKER = ["docker", "--context", "colima-ops-lab"]


@pytest.fixture(scope="module")
def redpanda_bootstrap():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    name = "ops-bus-test-" + uuid.uuid4().hex[:12]
    command = DOCKER + [
        "run", "-d", "--name", name, "--rm", "-p", f"127.0.0.1:{port}:9092",
        "redpandadata/redpanda:v26.3.1", "redpanda", "start", "--mode", "dev-container",
        "--smp", "1", "--memory", "1G", "--overprovisioned",
        "--kafka-addr", "0.0.0.0:9092", "--advertise-kafka-addr", f"127.0.0.1:{port}",
    ]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=900)
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            result = subprocess.run(
                DOCKER + ["exec", name, "rpk", "cluster", "health", "--exit-when-healthy"],
                capture_output=True, timeout=10)
            if result.returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.fail("Redpanda test broker did not become healthy within 90 seconds")
        yield f"127.0.0.1:{port}"
    finally:
        subprocess.run(DOCKER + ["rm", "-f", name], check=True, capture_output=True, timeout=30)


async def test_publish_consume_commits_postgres_row(redpanda_bootstrap):
    database_url = os.environ.get(
        "OPS_TEST_DATABASE_URL", "postgresql://ops_test:ops_test@127.0.0.1:55432/ops_test")
    topic = "ops-integration-" + uuid.uuid4().hex[:12]
    group = "ops-integration-" + uuid.uuid4().hex[:12]
    event = Envelope(id=uuid.uuid4().hex, source="integration", type="ops.deploy.v1",
                     subject="example", time=datetime.now(UTC), data={"version": "v2"})
    bus = KafkaBus(redpanda_bootstrap)
    await bus.start()
    task = None
    try:
        assert (await bus.healthcheck())[0]
        async with await psycopg.AsyncConnection.connect(database_url) as conn:
            await conn.execute("CREATE TEMP TABLE bus_events(id text PRIMARY KEY, envelope jsonb)")
            await conn.commit()
            received = asyncio.Event()

            async def handle(envelope):
                await conn.execute("INSERT INTO bus_events VALUES(%s,%s)",
                                   (envelope.id, Jsonb(envelope.model_dump(mode="json"))))
                await conn.commit()
                received.set()

            await bus.publish(topic, "example", event)
            task = asyncio.create_task(bus.consume([topic], group, handle))
            await asyncio.wait_for(received.wait(), 30)
            cursor = await conn.execute("SELECT id,envelope FROM bus_events")
            rows = await cursor.fetchall()
            assert rows == [(event.id, event.model_dump(mode="json"))]
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await bus.stop()
