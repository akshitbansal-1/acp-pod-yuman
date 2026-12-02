import asyncio
import base64
from contextlib import suppress
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiokafka import TopicPartition

from ops_copilot.bus.kafka import KafkaBus
from ops_copilot.bus.memory import MemoryBus
from ops_copilot.models import Envelope


def envelope(number=1):
    return Envelope(id=str(number), source="test", type="ops.deploy.v1", subject="svc",
                    time=datetime.now(UTC), data={"number": number})


@pytest.fixture
def kafka(monkeypatch):
    producer = SimpleNamespace(start=AsyncMock(), stop=AsyncMock(), send_and_wait=AsyncMock())
    consumer = MagicMock()
    consumer.start = AsyncMock()
    consumer.stop = AsyncMock()
    consumer.commit = AsyncMock()
    admin = SimpleNamespace(
        start=AsyncMock(),
        close=AsyncMock(),
        describe_cluster=AsyncMock(return_value={"brokers": {0}}),
    )
    producer_cls = MagicMock(return_value=producer)
    consumer_cls = MagicMock(return_value=consumer)
    admin_cls = MagicMock(return_value=admin)
    monkeypatch.setattr("ops_copilot.bus.kafka.AIOKafkaProducer", producer_cls)
    monkeypatch.setattr("ops_copilot.bus.kafka.AIOKafkaConsumer", consumer_cls)
    monkeypatch.setattr("ops_copilot.bus.kafka.AIOKafkaAdminClient", admin_cls)
    return SimpleNamespace(producer=producer, consumer=consumer, admin=admin,
                           producer_cls=producer_cls, consumer_cls=consumer_cls,
                           admin_cls=admin_cls)


async def test_kafka_producer_requires_ack_and_idempotence(kafka):
    bus = KafkaBus("broker:9092")
    await bus.start()
    value = envelope()
    await bus.publish("ops.changes", "svc", value)
    kafka.producer_cls.assert_called_once_with(
        bootstrap_servers="broker:9092", acks="all", enable_idempotence=True)
    kafka.producer.send_and_wait.assert_awaited_once_with(
        "ops.changes", value.to_kafka(), key=b"svc")
    assert await bus.healthcheck() == (True, "Kafka metadata available")
    kafka.admin_cls.assert_called_once_with(
        bootstrap_servers="broker:9092", request_timeout_ms=4000)
    kafka.admin.start.assert_awaited_once()
    kafka.admin.describe_cluster.assert_awaited_once()
    kafka.admin.close.assert_awaited_once()
    await bus.stop()
    assert (await bus.healthcheck())[0] is False


async def test_kafka_healthcheck_reports_admin_failure_despite_cached_producer(kafka):
    bus = KafkaBus("broker:9092")
    await bus.start()
    kafka.admin.describe_cluster.side_effect = RuntimeError("sensitive broker detail")

    assert await bus.healthcheck() == (False, "Kafka metadata unavailable")
    kafka.admin.close.assert_awaited_once()


async def test_kafka_healthcheck_uses_bounded_timeout_and_closes_admin(kafka, monkeypatch):
    timeout = MagicMock()

    class ExpiredTimeout:
        async def __aenter__(self):
            raise TimeoutError

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    timeout.return_value = ExpiredTimeout()
    monkeypatch.setattr("ops_copilot.bus.kafka.asyncio.timeout", timeout)
    bus = KafkaBus("broker:9092")
    await bus.start()

    assert await bus.healthcheck() == (False, "Kafka metadata unavailable")
    timeout.assert_called_once_with(5)
    kafka.admin.start.assert_not_awaited()
    kafka.admin.close.assert_awaited_once()


async def test_kafka_start_failure_closes_producer(kafka):
    kafka.producer.start.side_effect = RuntimeError("unavailable")
    bus = KafkaBus("broker:9092")
    with pytest.raises(RuntimeError):
        await bus.start()
    kafka.producer.stop.assert_awaited_once()
    assert bus.producer is None


async def test_kafka_commit_follows_handler_and_preserves_order(kafka):
    values = [envelope(1), envelope(2)]
    messages = [SimpleNamespace(topic="ops.changes", partition=1, offset=n, key=b"svc",
                                value=value.to_kafka()) for n, value in enumerate(values)]
    kafka.consumer.__aiter__.return_value = messages
    order = []

    async def handler(value):
        order.append(("handler", value.id))

    async def commit(offset):
        order.append(("commit", offset[TopicPartition("ops.changes", 1)]))

    kafka.consumer.commit.side_effect = commit
    await KafkaBus("broker:9092").consume(["ops.changes"], "group", handler)
    assert order == [("handler", "1"), ("commit", 1), ("handler", "2"), ("commit", 2)]
    kafka.consumer_cls.assert_called_once_with(
        "ops.changes", bootstrap_servers="broker:9092", group_id="group",
        enable_auto_commit=False, auto_offset_reset="earliest")
    kafka.consumer.stop.assert_awaited_once()


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_kafka_failure_or_cancel_never_commits(kafka, failure):
    kafka.consumer.__aiter__.return_value = [SimpleNamespace(
        topic="ops.changes", partition=0, offset=0, key=b"svc", value=envelope().to_kafka())]
    handler = AsyncMock(side_effect=failure())
    with pytest.raises(failure):
        await KafkaBus("broker:9092").consume(["ops.changes"], "group", handler)
    kafka.consumer.commit.assert_not_awaited()
    kafka.consumer.stop.assert_awaited_once()


@pytest.mark.parametrize("dlq_fails", [False, True])
async def test_kafka_malformed_message_commits_only_after_dlq_ack(kafka, dlq_fails):
    raw = b"invalid-json"
    kafka.consumer.__aiter__.return_value = [SimpleNamespace(
        topic="ops.changes", partition=2, offset=8, key=b"svc", value=raw)]
    bus = KafkaBus("broker:9092")
    await bus.start()
    handler = AsyncMock()
    order = []

    async def send(*args, **kwargs):
        order.append("dlq")
        if dlq_fails:
            raise RuntimeError("dlq down")

    async def commit(offset):
        order.append("commit")

    kafka.producer.send_and_wait.side_effect = send
    kafka.consumer.commit.side_effect = commit
    if dlq_fails:
        with pytest.raises(RuntimeError):
            await bus.consume(["ops.changes"], "group", handler)
        assert order == ["dlq"]
    else:
        await bus.consume(["ops.changes"], "group", handler)
        assert order == ["dlq", "commit"]
        topic, value = kafka.producer.send_and_wait.call_args.args
        assert topic == "ops.dlq"
        assert Envelope.from_kafka(value).data["raw_base64"] == base64.b64encode(raw).decode()
    handler.assert_not_awaited()
    await bus.stop()


async def test_memory_groups_order_and_replay_after_failure():
    bus = MemoryBus()
    values = [envelope(1), envelope(2)]
    for value in values:
        await bus.publish("ops.changes", "svc", value)
    with pytest.raises(RuntimeError):
        await bus.consume(["ops.changes"], "group", AsyncMock(side_effect=RuntimeError()))
    seen = []
    done = asyncio.Event()

    async def handle(value):
        seen.append(value.id)
        if len(seen) == 2:
            done.set()

    task = asyncio.create_task(bus.consume(["ops.changes"], "group", handle))
    try:
        await asyncio.wait_for(done.wait(), 1)
    finally:
        await bus.stop()
        await task
    assert seen == ["1", "2"]
    await bus.start()
    done.clear()
    seen.clear()
    task = asyncio.create_task(bus.consume(["ops.changes"], "other-group", handle))
    try:
        await asyncio.wait_for(done.wait(), 1)
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await bus.stop()
    assert seen == ["1", "2"]
