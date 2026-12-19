"""Sending of saved events."""

import asyncio
from uuid import UUID

from aio_pika.abc import AbstractConnection, AbstractExchange

from ....domain.errors import ApplicationError
from ..postgres.outbox import PostgresOutbox
from .broker import (
    CANCEL_ROUTING_KEY,
    Broker,
    build_message,
    declare_exchange,
    declare_jobs,
)

# Events that another process saved but could not send are found this often.
_SWEEP_SECONDS = 30


class RabbitMessenger:
    """Send events that were saved, until RabbitMQ has confirmed each of them."""

    def __init__(self, broker: Broker, outbox: PostgresOutbox) -> None:
        self._broker = broker
        self._outbox = outbox
        self._loop: asyncio.AbstractEventLoop | None = None
        self._news = asyncio.Event()
        self._cancellations: set[UUID] = set()

    async def run(self) -> None:
        """Send events for as long as the process lives."""
        self._loop = asyncio.get_running_loop()
        await self._broker.keep_connected(self._relay)

    def events_saved(self) -> None:
        """Send the events that were just saved."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._news.set)

    def cancel_requested(self, run_id: UUID) -> None:
        """Tell the workers to stop a run."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._cancellations.add, run_id)
            self._loop.call_soon_threadsafe(self._news.set)

    async def _relay(self, connection: AbstractConnection) -> None:
        channel = await connection.channel(publisher_confirms=True)
        exchange = await declare_exchange(channel)
        # Without this queue, RabbitMQ would drop the jobs.
        await declare_jobs(channel, exchange)
        while True:
            self._news.clear()
            for run_id in tuple(self._cancellations):
                await exchange.publish(
                    build_message(run_id), CANCEL_ROUTING_KEY, mandatory=False
                )
                self._cancellations.discard(run_id)
            await self._send_events(exchange)
            try:
                async with asyncio.timeout(_SWEEP_SECONDS):
                    await self._news.wait()
            except TimeoutError:
                continue

    async def _send_events(self, exchange: AbstractExchange) -> None:
        try:
            while events := await asyncio.to_thread(self._outbox.pending):
                for event in events:
                    await exchange.publish(
                        build_message(event.run_id, event.sequence),
                        event.type.value,
                        mandatory=False,
                    )
                await asyncio.to_thread(self._outbox.mark_published, events)
        except ApplicationError:
            # The database is unavailable. The next sweep sends what is left.
            return
