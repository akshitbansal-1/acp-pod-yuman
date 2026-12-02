"""Idempotent Kafka publishing and acknowledgement after durable handling.

https://aiokafka.readthedocs.io/en/stable/producer.html#idempotent-produce
https://aiokafka.readthedocs.io/en/stable/consumer.html#manual-vs-automatic-committing
"""

import asyncio
import base64
from datetime import UTC, datetime

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from pydantic import ValidationError

from ops_copilot.bus.base import Handler
from ops_copilot.models import Envelope, deterministic_id


class KafkaBus:
    def __init__(self, bootstrap_servers: str):
        self.bootstrap_servers = bootstrap_servers
        self.producer = None
        self._consumers = set()

    async def start(self) -> None:
        self.producer = AIOKafkaProducer(
            bootstrap_servers=self.bootstrap_servers, acks="all", enable_idempotence=True)
        try:
            await self.producer.start()
        except BaseException:
            await self.producer.stop()
            self.producer = None
            raise

    async def stop(self) -> None:
        for consumer in list(self._consumers):
            await consumer.stop()
        if self.producer is not None:
            await self.producer.stop()
            self.producer = None

    async def publish(self, topic: str, key: str, envelope: Envelope) -> None:
        if self.producer is None:
            raise RuntimeError("Kafka bus is not started")
        await self.producer.send_and_wait(topic, envelope.to_kafka(), key=key.encode())

    async def consume(self, topics: list[str], group: str, handler: Handler) -> None:
        consumer = AIOKafkaConsumer(
            *topics, bootstrap_servers=self.bootstrap_servers, group_id=group,
            enable_auto_commit=False, auto_offset_reset="earliest")
        self._consumers.add(consumer)
        try:
            await consumer.start()
            async for message in consumer:
                try:
                    envelope = Envelope.from_kafka(message.value)
                except ValidationError:
                    envelope = Envelope(
                        id=deterministic_id(f"{message.topic}|{message.partition}|{message.offset}"),
                        source="worker/kafka", type="ops.dlq.v1", subject=message.topic,
                        time=datetime.now(UTC), data={
                            "topic": message.topic, "partition": message.partition,
                            "offset": message.offset, "error": "Invalid event envelope",
                            "raw_base64": base64.b64encode(message.value or b"").decode(),
                        })
                    key = (message.key or b"-").decode("utf-8", errors="replace")
                    await self.publish("ops.dlq", key, envelope)
                else:
                    await handler(envelope)
                # Commit only this partition, and only after DB handling or DLQ acknowledgement.
                await consumer.commit({
                    TopicPartition(message.topic, message.partition): message.offset + 1})
        finally:
            self._consumers.discard(consumer)
            await consumer.stop()

    async def healthcheck(self) -> tuple[bool, str]:
        if self.producer is None:
            return False, "Kafka bus is not started"
        admin = AIOKafkaAdminClient(
            bootstrap_servers=self.bootstrap_servers,
            request_timeout_ms=4000,
        )
        try:
            try:
                async with asyncio.timeout(5):
                    await admin.start()
                    metadata = await admin.describe_cluster()
                return bool(metadata["brokers"]), "Kafka metadata available"
            finally:
                await admin.close()
        except Exception:
            return False, "Kafka metadata unavailable"
