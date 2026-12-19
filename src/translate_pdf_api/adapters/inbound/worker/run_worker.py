"""Loop that receives runs from RabbitMQ and executes them one by one."""

import asyncio
import logging
from uuid import UUID

from aio_pika.abc import AbstractConnection, AbstractIncomingMessage

from ....application.execution import RunExecutor
from ....application.ports import Claim
from ....domain.errors import ApplicationError
from ...outbound.rabbitmq.broker import (
    CANCEL_ROUTING_KEY,
    Broker,
    declare_exchange,
    declare_jobs,
    declare_private_queue,
    read_run_id,
)

logger = logging.getLogger(__name__)

_RETRY_SECONDS = 5


class RunWorker:
    """Execute one run at a time. A job is confirmed only when its run has ended."""

    def __init__(self, broker: Broker, executor: RunExecutor) -> None:
        self._broker = broker
        self._executor = executor
        self._active: tuple[UUID, asyncio.Task[None]] | None = None

    async def run(self) -> None:
        """Execute runs for as long as the process lives."""
        await self._broker.keep_connected(self._consume)

    async def _consume(self, connection: AbstractConnection) -> None:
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
        await cancellations.consume(self._on_cancel, no_ack=True)
        logger.info("Worker ready")
        async with jobs.iterator() as messages:
            async for message in messages:
                await self._process(message)

    async def _process(self, message: AbstractIncomingMessage) -> None:
        run_id = read_run_id(message.body)
        if run_id is not None:
            try:
                claim = await self._executor.claim(
                    run_id, redelivered=bool(message.redelivered)
                )
                if claim is not None:
                    await self._execute(claim)
            except ApplicationError:
                logger.warning("Run postponed run_id: %s", run_id)
                await asyncio.sleep(_RETRY_SECONDS)
                await message.nack(requeue=True)
                return
        await message.ack()

    async def _execute(self, claim: Claim) -> None:
        """Run until the end or a cancellation.

        A run also goes on without RabbitMQ. If the job went to another worker
        meanwhile, this one notices it at its next write and stops.
        """
        task = asyncio.create_task(self._executor.execute(claim))
        self._active = (claim.run_id, task)
        try:
            await asyncio.wait({task})
        finally:
            self._active = None
            if not task.done():
                # The worker is stopping.
                task.cancel()
                await asyncio.wait({task})
        if task.cancelled():
            await self._executor.cancel(claim)
        else:
            task.result()

    async def _on_cancel(self, message: AbstractIncomingMessage) -> None:
        run_id = read_run_id(message.body)
        if self._active is not None and self._active[0] == run_id:
            self._active[1].cancel()
