"""News about runs."""

import asyncio
import os
import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.adapters.outbound.rabbitmq.broker import (
    build_message,
    declare_exchange,
)
from translate_pdf_api.adapters.outbound.rabbitmq.event_feed import RabbitEventFeed
from translate_pdf_api.application.ports import EventFeed

from ....support.broker import connect_broker, open_broker, until
from ....support.models import ModelTestCase


class FollowTest(ModelTestCase):
    """Signals come and go."""

    def test_followers_are_forgotten(self) -> None:
        """Nothing stays behind after the last one."""
        feed = RabbitEventFeed(Mock())
        run_id = uuid7()

        with feed.follow(run_id) as first, feed.follow(run_id) as second:
            self.assertIsNot(first, second)
            self.assertEqual(feed._followers[run_id], {first, second})

        self.assertNotIn(run_id, feed._followers)

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(RabbitEventFeed, EventFeed)


@unittest.skipUnless("TEST_BROKER_PORT" in os.environ, "needs a test RabbitMQ")
class ListenTest(unittest.IsolatedAsyncioTestCase):
    """With a real broker."""

    async def test_wakes_the_followers_of_a_run(self) -> None:
        """Also once after every new connection."""
        feed = RabbitEventFeed(open_broker())
        run_id, other_id = uuid7(), uuid7()

        with feed.follow(run_id) as news, feed.follow(other_id) as other:
            task = asyncio.create_task(feed.run())
            try:
                async with asyncio.timeout(10):
                    await news.wait()
                    await other.wait()
                news.clear()
                other.clear()
                async with await connect_broker() as connection:
                    channel = await connection.channel()
                    exchange = await declare_exchange(channel)
                    # Ignored: no run, and nobody follows it.
                    await exchange.publish(build_message(uuid7()), "x")
                    with self.assertLogs(level="WARNING"):
                        message = build_message(uuid7())
                        message.body = b"broken"
                        await exchange.publish(message, "x")
                        await exchange.publish(build_message(run_id, 1), "x")
                        await until(news.is_set)
                self.assertFalse(other.is_set())
            finally:
                task.cancel()
                await asyncio.wait({task})

