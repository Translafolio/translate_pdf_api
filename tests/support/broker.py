"""The test RabbitMQ, described by these variables:

    TEST_BROKER_PORT, TEST_BROKER_USER, TEST_BROKER_PASSWORD
"""

import asyncio
import os
from collections.abc import Callable

import aio_pika
from aio_pika.abc import AbstractConnection

from translate_pdf_api.adapters.outbound.rabbitmq.broker import Broker


def open_broker() -> Broker:
    """The broker as the app would use it."""
    return Broker(
        host="127.0.0.1",
        port=int(os.environ["TEST_BROKER_PORT"]),
        user=os.environ["TEST_BROKER_USER"],
        password=os.environ["TEST_BROKER_PASSWORD"],
    )


async def connect_broker() -> AbstractConnection:
    """A connection of the test's own."""
    return await aio_pika.connect(
        host="127.0.0.1",
        port=int(os.environ["TEST_BROKER_PORT"]),
        login=os.environ["TEST_BROKER_USER"],
        password=os.environ["TEST_BROKER_PASSWORD"],
    )


async def delete_job_queue() -> None:
    """Forget jobs that another test left behind."""
    async with await connect_broker() as connection:
        channel = await connection.channel()
        await channel.queue_delete("translate_pdf.jobs")


async def until(condition: Callable[[], bool]) -> None:
    """Wait for something that happens in another task."""
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)
