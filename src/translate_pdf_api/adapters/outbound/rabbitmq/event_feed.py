"""News about runs from RabbitMQ."""

import asyncio
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from aio_pika.abc import AbstractConnection

from .broker import Broker, declare_exchange, declare_private_queue, read_run_id


class RabbitEventFeed:
    """Receive every event once per process, and wake whoever follows its run."""

    def __init__(self, broker: Broker) -> None:
        self._broker = broker
        self._followers: defaultdict[UUID, set[asyncio.Event]] = defaultdict(set)

    async def run(self) -> None:
        """Receive events for as long as the process lives."""
        await self._broker.keep_connected(self._listen)

    @contextmanager
    def follow(self, run_id: UUID) -> Iterator[asyncio.Event]:
        """Return a signal that is set whenever the run has new events."""
        news = asyncio.Event()
        self._followers[run_id].add(news)
        try:
            yield news
        finally:
            self._followers[run_id].discard(news)
            if not self._followers[run_id]:
                del self._followers[run_id]

    async def _listen(self, connection: AbstractConnection) -> None:
        channel = await connection.channel()
        exchange = await declare_exchange(channel)
        queue = await declare_private_queue(channel, exchange, "#")
        async with queue.iterator(no_ack=True) as messages:
            # Anything may have happened while there was no connection.
            for followers in self._followers.values():
                for news in followers:
                    news.set()
            async for message in messages:
                run_id = read_run_id(message.body)
                if run_id is not None:
                    for news in self._followers.get(run_id, ()):
                        news.set()
