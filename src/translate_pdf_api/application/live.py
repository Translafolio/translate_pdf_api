"""Runs followed live."""

import asyncio
from collections import Counter
from collections.abc import AsyncGenerator
from uuid import UUID

from ..domain.errors import ApplicationError, ProblemCode
from ..domain.run import RunEvent
from ..domain.user import Session
from .accounts import Accounts
from .ports import EventFeed, RunStore

MAX_STREAMS_PER_USER = 10

_BATCH_SIZE = 200
_IDLE_SECONDS = 15
_SESSION_CHECK_SECONDS = 30


class LiveRuns:
    """Send a run's events to its owner as they happen.

    The feed only says that there is something new. The events always come from the
    store, which makes their order, completeness and ownership certain.
    """

    def __init__(self, runs: RunStore, accounts: Accounts, feed: EventFeed) -> None:
        self._runs = runs
        self._accounts = accounts
        self._feed = feed
        self._streams: Counter[UUID] = Counter()

    async def follow(
        self, session: Session, run_id: UUID, after: int
    ) -> AsyncGenerator[RunEvent | None]:
        """Return the events after a sequence number, up to the end of the run.

        Yields None now and then while nothing happens, to keep connections open.
        """
        await asyncio.to_thread(self._runs.get_run, session.user_id, run_id)
        if self._streams[session.user_id] >= MAX_STREAMS_PER_USER:
            raise ApplicationError(
                ProblemCode.TOO_MANY_STREAMS,
                f"You can follow {MAX_STREAMS_PER_USER} runs at a time",
                retry_after_seconds=_SESSION_CHECK_SECONDS,
            )
        return self._events(session, run_id, after)

    async def _events(
        self, session: Session, run_id: UUID, after: int
    ) -> AsyncGenerator[RunEvent | None]:
        user_id = session.user_id
        loop = asyncio.get_running_loop()
        next_check = loop.time() + _SESSION_CHECK_SECONDS
        finished = False
        self._streams[user_id] += 1
        try:
            with self._feed.follow(run_id) as news:
                while True:
                    if loop.time() >= next_check:
                        if not await asyncio.to_thread(
                            self._accounts.is_active, session
                        ):
                            return
                        next_check = loop.time() + _SESSION_CHECK_SECONDS
                    # Cleared before reading, so nothing that follows is missed.
                    news.clear()
                    events = await asyncio.to_thread(
                        self._runs.list_events, user_id, run_id, after, _BATCH_SIZE
                    )
                    for event in events:
                        yield event
                        after = event.sequence
                    if events:
                        # Rendering pages again adds events after the end of a run,
                        # so the stream only ends where nothing follows the end.
                        finished = events[-1].details.type.ends_run
                        continue
                    if finished:
                        # The client already had the last event.
                        return
                    run = await asyncio.to_thread(self._runs.get_run, user_id, run_id)
                    if run.finished_at is not None:
                        finished = True
                        continue
                    try:
                        async with asyncio.timeout(_IDLE_SECONDS):
                            await news.wait()
                    except TimeoutError:
                        yield None
        except ApplicationError:
            # The database is unavailable. The client reconnects and continues.
            return
        finally:
            self._streams[user_id] -= 1
            if not self._streams[user_id]:
                del self._streams[user_id]
