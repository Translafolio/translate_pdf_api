"""Jobs and cancellations from RabbitMQ."""

import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from aio_pika.abc import AbstractConnection, AbstractIncomingMessage

from .broker import (
    CANCEL_ROUTING_KEY,
    Broker,
    declare_exchange,
    declare_jobs,
    declare_private_queue,
    read_run_id,
)

logger = logging.getLogger(__name__)


class RabbitJobQueue:
    """Receive one job at a time, and every cancellation."""

    def __init__(self, broker: Broker) -> None:
        self._broker = broker

    async def consume(
        self,
        process: Callable[[UUID], Awaitable[bool]],
        cancel: Callable[[UUID], None],
    ) -> None:
        """Hand out jobs for as long as the process lives."""

        async def on_cancel(message: AbstractIncomingMessage) -> None:
            run_id = read_run_id(message.body)
            if run_id is not None:
                cancel(run_id)

        async def receive(connection: AbstractConnection) -> None:
            channel = await connection.channel()
            # One job at a time; the others go to workers that are free.
            await channel.set_qos(prefetch_count=1)
            exchange = await declare_exchange(channel)
            jobs = await declare_jobs(channel, exchange)
            cancel_channel = await connection.channel()
            cancellations = await declare_private_queue(
                cancel_channel,
                await declare_exchange(cancel_channel),
                CANCEL_ROUTING_KEY,
            )
            await cancellations.consume(on_cancel, no_ack=True)
            logger.info("Worker ready")
            async with jobs.iterator() as messages:
                async for message in messages:
                    run_id = read_run_id(message.body)
                    # A malformed job is confirmed, as it would never get better.
                    if run_id is None or await process(run_id):
                        await message.ack()
                    else:
                        await message.nack(requeue=True)

        await self._broker.keep_connected(receive)
