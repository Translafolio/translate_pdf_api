"""Connections, declarations and messages."""

import asyncio
import json
import os
import secrets
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid7

from aio_pika import DeliveryMode
from aio_pika.abc import AbstractConnection
from aio_pika.exceptions import ChannelInvalidStateError

from translate_pdf_api.adapters.outbound.rabbitmq import broker
from translate_pdf_api.adapters.outbound.rabbitmq.broker import (
    CANCEL_ROUTING_KEY,
    Broker,
    build_message,
    declare_exchange,
    declare_jobs,
    declare_private_queue,
    read_run_id,
)

from ....support.broker import connect_broker, delete_job_queue, open_broker, until


class MessageTest(unittest.TestCase):
    """Messages only hold IDs."""

    def test_round_trip(self) -> None:
        """Persistent JSON with the run and maybe the sequence."""
        run_id = uuid7()

        message = build_message(run_id, 3)

        self.assertEqual(
            json.loads(message.body), {"run_id": str(run_id), "sequence": 3}
        )
        self.assertEqual(message.content_type, "application/json")
        self.assertEqual(message.delivery_mode, DeliveryMode.PERSISTENT)
        self.assertEqual(read_run_id(message.body), run_id)
        self.assertIsNone(json.loads(build_message(run_id).body)["sequence"])

    def test_malformed(self) -> None:
        """Ignored with a warning."""
        for body in (b"", b"[]", b"{}", b'{"run_id": 1}', b'{"run_id": "x"}', b"\xff"):
            with self.subTest(body=body), self.assertLogs(broker.logger, "WARNING"):
                self.assertIsNone(read_run_id(body))

    def test_cancel_key(self) -> None:
        """Workers and senders agree on it."""
        self.assertEqual(CANCEL_ROUTING_KEY, "cancel_requested")


class _Stop(Exception):
    pass


class KeepConnectedTest(unittest.IsolatedAsyncioTestCase):
    """Starting over when the connection is lost."""

    async def test_retries_after_failures(self) -> None:
        """Only the kind of the error is logged."""
        errors = [OSError("host"), ChannelInvalidStateError("x"), _Stop()]
        used: list[bool] = []

        async def use(_: AbstractConnection) -> None:
            used.append(True)
            raise errors.pop(0)

        with (
            patch.object(broker, "_RETRY_SECONDS", 0),
            self.assertLogs(broker.logger, "WARNING") as logs,
            self.assertRaises(_Stop),
        ):
            await open_broker().keep_connected(use)

        self.assertEqual(len(used), 3)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                "RabbitMQ unavailable error: OSError",
                "RabbitMQ unavailable error: ChannelInvalidStateError",
            ],
        )

    async def test_connects_again_after_use(self) -> None:
        """A connection that ends quietly is replaced."""
        used: list[bool] = []

        async def use(_: AbstractConnection) -> None:
            used.append(True)
            if len(used) == 2:
                raise _Stop

        with patch.object(broker, "_RETRY_SECONDS", 0), self.assertRaises(_Stop):
            await open_broker().keep_connected(use)

    async def test_unreachable(self) -> None:
        """Keeps trying."""
        unreachable = Broker(
            host="127.0.0.1", port=1, user="u", password=secrets.token_hex(8)
        )

        async def use(_: AbstractConnection) -> None:
            self.fail("Connected")

        with (
            patch.object(broker, "_RETRY_SECONDS", 0.01),
            self.assertLogs(broker.logger, "WARNING") as logs,
        ):
            task = asyncio.create_task(unreachable.keep_connected(use))
            await until(lambda: len(logs.records) > 1)
            task.cancel()
            await asyncio.wait({task})


@unittest.skipUnless("TEST_BROKER_PORT" in os.environ, "needs a test RabbitMQ")
class DeclarationTest(unittest.IsolatedAsyncioTestCase):
    """What exists on the broker."""

    async def test_jobs_and_private_queues(self) -> None:
        """Run-queued events become jobs; private queues have their own key."""
        await delete_job_queue()
        async with await connect_broker() as connection:
            channel = await connection.channel()
            exchange = await declare_exchange(channel)
            jobs = await declare_jobs(channel, exchange)
            private = await declare_private_queue(channel, exchange, "mine")

            self.assertEqual(exchange.name, "translate_pdf.runs")
            self.assertEqual(jobs.name, "translate_pdf.jobs")
            self.assertEqual(
                jobs.arguments,
                {
                    "x-queue-type": "quorum",
                    "x-delivery-limit": -1,
                    "x-consumer-timeout": int(timedelta(hours=5).total_seconds()) * 1000,
                },
            )
            run_id = uuid7()
            await exchange.publish(build_message(run_id), "run_queued")
            await exchange.publish(build_message(run_id, 2), "mine")

            for queue in (jobs, private):
                async with asyncio.timeout(10):
                    message = await queue.iterator(no_ack=True).__aiter__().__anext__()
                self.assertEqual(read_run_id(message.body), run_id)
