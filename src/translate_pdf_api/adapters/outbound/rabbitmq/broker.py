"""Connection to RabbitMQ, and what is declared there."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID

import aio_pika
from aio_pika.abc import (
    AbstractChannel,
    AbstractConnection,
    AbstractExchange,
    AbstractQueue,
)
from aio_pika.exceptions import AMQPError, ChannelInvalidStateError

from ....domain.run import RUN_TIME_LIMIT, RunEventType

logger = logging.getLogger(__name__)

CANCEL_ROUTING_KEY = "cancel_requested"

_EXCHANGE = "translate_pdf.runs"
_JOBS_QUEUE = "translate_pdf.jobs"
# A job is confirmed when its run ends. RabbitMQ must not give up on it sooner.
_JOB_TIMEOUT = RUN_TIME_LIMIT + timedelta(hours=1)
_RETRY_SECONDS = 5


class Broker:
    """Connect to RabbitMQ, for as long as the process lives."""

    def __init__(self, *, host: str, port: int, user: str, password: str) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password

    async def keep_connected(
        self, use: Callable[[AbstractConnection], Awaitable[None]]
    ) -> None:
        """Connect and use the connection, starting over whenever it is lost."""
        while True:
            try:
                connection = await aio_pika.connect(
                    host=self._host,
                    port=self._port,
                    login=self._user,
                    password=self._password,
                    timeout=10,
                )
                async with connection:
                    await use(connection)
            except (AMQPError, ChannelInvalidStateError, OSError) as error:
                # The message can name hosts, so only its kind is logged.
                logger.warning("RabbitMQ unavailable error: %s", type(error).__name__)
            await asyncio.sleep(_RETRY_SECONDS)


async def declare_exchange(channel: AbstractChannel) -> AbstractExchange:
    """Declare the exchange that every message goes through, by event type."""
    return await channel.declare_exchange(
        _EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
    )


async def declare_jobs(
    channel: AbstractChannel, exchange: AbstractExchange
) -> AbstractQueue:
    """Declare the queue that the workers share."""
    queue = await channel.declare_queue(
        _JOBS_QUEUE,
        durable=True,
        arguments={
            "x-queue-type": "quorum",
            # PostgreSQL counts the attempts, so RabbitMQ must never drop a job.
            "x-delivery-limit": -1,
            "x-consumer-timeout": int(_JOB_TIMEOUT.total_seconds() * 1000),
        },
    )
    await queue.bind(exchange, RunEventType.RUN_QUEUED.value)
    return queue


async def declare_private_queue(
    channel: AbstractChannel, exchange: AbstractExchange, routing_key: str
) -> AbstractQueue:
    """Declare a queue for this process alone, which disappears with it."""
    queue = await channel.declare_queue(
        exclusive=True, auto_delete=True, arguments={"x-max-length": 10_000}
    )
    await queue.bind(exchange, routing_key)
    return queue


def build_message(run_id: UUID, sequence: int | None = None) -> aio_pika.Message:
    """Build a message. It only holds IDs; the rest is in PostgreSQL."""
    body = {"run_id": str(run_id), "sequence": sequence}
    return aio_pika.Message(
        json.dumps(body).encode("utf-8"),
        content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
    )


def read_run_id(body: bytes) -> UUID | None:
    """Return the run a message is about, or None when it is malformed."""
    try:
        return UUID(json.loads(body)["run_id"])
    except (AttributeError, KeyError, TypeError, ValueError):
        logger.warning("Ignored a malformed message")
        return None
