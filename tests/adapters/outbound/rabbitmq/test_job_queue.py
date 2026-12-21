"""Jobs and cancellations."""

import asyncio
import os
import unittest
from uuid import UUID, uuid7

from aio_pika.abc import AbstractExchange

from translate_pdf_api.adapters.outbound.rabbitmq.broker import (
    CANCEL_ROUTING_KEY,
    build_message,
    declare_exchange,
    declare_jobs,
)
from translate_pdf_api.adapters.outbound.rabbitmq.job_queue import RabbitJobQueue
from translate_pdf_api.application.ports import JobQueue

from ....support.broker import connect_broker, delete_job_queue, open_broker, until
from ....support.models import ModelTestCase


@unittest.skipUnless("TEST_BROKER_PORT" in os.environ, "needs a test RabbitMQ")
class ConsumeTest(unittest.IsolatedAsyncioTestCase):
    """With a real broker."""

    async def _publish(
        self, exchange: AbstractExchange, key: str, run_id: UUID | None
    ) -> None:
        message = build_message(run_id or uuid7())
        if run_id is None:
            message.body = b"broken"
        await exchange.publish(message, key)

    async def test_jobs_and_cancellations(self) -> None:
        """One job at a time, redelivered until it was processed."""
        await delete_job_queue()
        first, second, canceled = uuid7(), uuid7(), uuid7()
        processed: list[UUID] = []
        cancellations: list[UUID] = []
        release = asyncio.Event()

        async def process(run_id: UUID) -> bool:
            processed.append(run_id)
            await release.wait()
            # The first delivery of the second job asks for another one.
            return run_id != second or processed.count(second) > 1

        async with await connect_broker() as connection:
            channel = await connection.channel()
            exchange = await declare_exchange(channel)
            await declare_jobs(channel, exchange)
            with self.assertLogs(level="INFO") as logs:
                task = asyncio.create_task(
                    RabbitJobQueue(open_broker()).consume(
                        process, cancellations.append
                    )
                )
                try:
                    await until(
                        lambda: any("Worker ready" in line for line in logs.output)
                    )
                    for run_id in (None, first, second):
                        await self._publish(exchange, "run_queued", run_id)
                    await until(lambda: processed == [first])
                    for run_id in (None, canceled):
                        await self._publish(exchange, CANCEL_ROUTING_KEY, run_id)
                    # A cancellation arrives while a job is being processed.
                    await until(lambda: cancellations == [canceled])
                    self.assertEqual(processed, [first])
                    release.set()
                    await until(lambda: processed == [first, second, second])
                finally:
                    task.cancel()
                    await asyncio.wait({task})


class JobQueuePortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(RabbitJobQueue, JobQueue)
