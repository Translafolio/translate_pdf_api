"""Sending saved events."""

import asyncio
import os
import unittest
from collections.abc import Sequence
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid7

from translate_pdf_api.adapters.outbound.rabbitmq import messenger
from translate_pdf_api.adapters.outbound.rabbitmq.broker import (
    CANCEL_ROUTING_KEY,
    declare_exchange,
    declare_private_queue,
    read_run_id,
)
from translate_pdf_api.adapters.outbound.rabbitmq.messenger import RabbitMessenger
from translate_pdf_api.application.ports import Messenger, UnsentEvent
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import RunEventType

from ....support.broker import connect_broker, delete_job_queue, open_broker, until
from ....support.models import ModelTestCase


class FakeOutbox:
    """Events that wait to be sent."""

    def __init__(self) -> None:
        self.waiting: list[UnsentEvent] = []
        self.sent: list[UnsentEvent] = []
        self.available = True

    def pending(self) -> list[UnsentEvent]:
        """Return everything that waits."""
        if not self.available:
            raise ApplicationError(ProblemCode.UNAVAILABLE, "Later")
        return list(self.waiting)

    def mark_published(self, events: Sequence[UnsentEvent]) -> None:
        """Move them to the sent ones."""
        self.sent.extend(events)
        del self.waiting[: len(events)]


class NotRunningTest(ModelTestCase):
    """Before the messenger runs."""

    def test_calls_do_nothing(self) -> None:
        """Nothing is lost, as the events are saved."""
        quiet = RabbitMessenger(Mock(), FakeOutbox())

        quiet.events_saved()
        quiet.cancel_requested(uuid7())

        self.assertFalse(quiet._news.is_set())
        self.assertEqual(quiet._cancellations, set())

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(RabbitMessenger, Messenger)


class SweepTest(unittest.IsolatedAsyncioTestCase):
    """Without news, the outbox is still read now and then."""

    async def test_sweeps(self) -> None:
        """Events of other processes are found."""
        outbox = FakeOutbox()
        connection = AsyncMock()
        sender = RabbitMessenger(Mock(), outbox)

        with (
            patch.object(messenger, "declare_exchange") as declare,
            patch.object(messenger, "declare_jobs"),
            patch.object(messenger, "_SWEEP_SECONDS", 0.01),
        ):
            declare.return_value = exchange = AsyncMock()
            task = asyncio.create_task(sender._relay(connection))
            # Longer than a sweep, with nothing to send and no news.
            await asyncio.sleep(0.05)
            outbox.waiting.append(UnsentEvent(uuid7(), 1, RunEventType.RUN_QUEUED))
            await until(lambda: bool(outbox.sent))
            task.cancel()
            await asyncio.wait({task})

        exchange.publish.assert_awaited_once()
        connection.channel.assert_awaited_once_with(publisher_confirms=True)


@unittest.skipUnless("TEST_BROKER_PORT" in os.environ, "needs a test RabbitMQ")
class RelayTest(unittest.IsolatedAsyncioTestCase):
    """With a real broker."""

    async def test_sends_events_and_cancellations(self) -> None:
        """Events by their type, and cancellations to every worker."""
        await delete_job_queue()
        outbox = FakeOutbox()
        sender = RabbitMessenger(open_broker(), outbox)
        first = UnsentEvent(uuid7(), 1, RunEventType.RUN_STARTED)
        second = UnsentEvent(uuid7(), 2, RunEventType.RUN_COMPLETED)
        canceled = uuid7()
        received: list[tuple[str | None, object]] = []

        async with await connect_broker() as connection:
            channel = await connection.channel()
            exchange = await declare_exchange(channel)
            queue = await declare_private_queue(channel, exchange, "#")

            async def receive() -> None:
                async with queue.iterator(no_ack=True) as messages:
                    async for message in messages:
                        received.append(
                            (message.routing_key, read_run_id(message.body))
                        )

            listener = asyncio.create_task(receive())
            outbox.waiting.append(first)
            task = asyncio.create_task(sender.run())
            try:
                await until(lambda: outbox.sent == [first])
                outbox.waiting.append(second)
                sender.events_saved()
                sender.cancel_requested(canceled)
                await until(lambda: len(received) == 3)
                outbox.available = False
                sender.events_saved()
                await asyncio.sleep(0.05)
                self.assertFalse(task.done())
            finally:
                for running in (task, listener):
                    running.cancel()
                await asyncio.wait({task, listener})

        self.assertEqual(
            sorted(received, key=str),
            sorted(
                [
                    ("run_started", first.run_id),
                    ("run_completed", second.run_id),
                    (CANCEL_ROUTING_KEY, canceled),
                ],
                key=str,
            ),
        )
        self.assertEqual(sender._cancellations, set())
