"""Runs followed live."""

import asyncio
import unittest
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock, patch
from uuid import UUID, uuid7

from translate_pdf_api.application import live
from translate_pdf_api.application.accounts import Accounts
from translate_pdf_api.application.live import MAX_STREAMS_PER_USER, LiveRuns
from translate_pdf_api.application.ports import RunStore, TextExtractionStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import RunEvent, RunEventType
from translate_pdf_api.domain.user import Session

from ..support.factories import NOW, event

_STARTED = event(1, RunEventType.RUN_STARTED)
_DONE = event(2, RunEventType.RUN_COMPLETED)


class FakeFeed:
    """A signal that the test sets."""

    def __init__(self) -> None:
        self.news: list[asyncio.Event] = []

    @contextmanager
    def follow(self, run_id: UUID) -> Iterator[asyncio.Event]:
        """Hand out a signal and keep it until the stream ends."""
        signal = asyncio.Event()
        self.news.append(signal)
        try:
            yield signal
        finally:
            self.news.remove(signal)


class LiveRunsTest(unittest.IsolatedAsyncioTestCase):
    """Follow an unfinished run."""

    def setUp(self) -> None:
        """Replace the store, the accounts and the feed."""
        self.store = Mock(spec=RunStore)
        self.store.has_finished.return_value = False
        self.extractions = Mock(spec=TextExtractionStore)
        self.accounts = Mock(spec=Accounts)
        self.accounts.is_active.return_value = True
        self.feed = FakeFeed()
        self.live = LiveRuns(
            self.store, self.extractions, self.accounts, self.feed
        )
        self.session = Session(uuid7(), b"hash", NOW)
        self.run_id = uuid7()

    def _events(self, *batches: list[RunEvent]) -> None:
        self.store.list_events.side_effect = [*batches, *[[]] * 1000]

    async def _follow(self, after: int = 0) -> AsyncGenerator[RunEvent | None]:
        return await self.live.follow(self.session, self.run_id, after)

    async def _all(self) -> list[RunEvent | None]:
        async with asyncio.timeout(5):
            return [item async for item in await self._follow()]

    async def test_ends_with_the_run(self) -> None:
        """The last event closes the stream and frees the signal."""
        self._events([_STARTED, _DONE])

        self.assertEqual(await self._all(), [_STARTED, _DONE])

        self.assertEqual(self.feed.news, [])
        self.store.has_finished.assert_called_with(self.session.user_id, self.run_id)

    async def test_goes_on_with_a_rendering_after_the_end(self) -> None:
        """Pages rendered again add events after the end, up to their own end."""
        queued = event(3, RunEventType.RUN_QUEUED)
        rendered = replace(_DONE, sequence=4)
        self._events([_STARTED, _DONE, queued], [rendered])

        self.assertEqual(await self._all(), [_STARTED, _DONE, queued, rendered])

    async def test_reads_on_after_a_batch(self) -> None:
        """Each read starts after the last event, and one more read ends it."""
        self._events([_STARTED], [_DONE])

        await self._all()

        self.assertEqual(
            [call.args[2] for call in self.store.list_events.call_args_list],
            [0, 1, 2],
        )

    async def test_waits_for_news_and_keeps_alive(self) -> None:
        """None now and then, until the signal brings the next event."""
        self._events([])
        with patch.object(live, "_IDLE_SECONDS", 0.01):
            stream = await self._follow()
            async with asyncio.timeout(5):
                self.assertIsNone(await anext(stream))
                self.store.list_events.side_effect = [[_DONE]]
                self.feed.news[0].set()
                self.assertEqual(await anext(stream), _DONE)
        await stream.aclose()

    async def test_client_that_had_the_last_event(self) -> None:
        """A finished run without news ends the stream after one more read."""
        self.store.has_finished.return_value = True
        self._events([])

        self.assertEqual(await self._all(), [])

        self.assertEqual(self.store.list_events.call_count, 2)

    async def test_ends_when_the_session_does(self) -> None:
        """A signed-out client gets nothing more."""
        self.accounts.is_active.return_value = False
        self._events([_STARTED])

        with patch.object(live, "_SESSION_CHECK_SECONDS", 0):
            self.assertEqual(await self._all(), [])

        self.accounts.is_active.assert_called_once_with(self.session)

    async def test_checks_the_session_again_later(self) -> None:
        """An active session goes on."""
        self._events([_DONE])

        with patch.object(live, "_SESSION_CHECK_SECONDS", 0):
            self.assertEqual(await self._all(), [_DONE])

    async def test_ends_quietly_without_the_database(self) -> None:
        """The client reconnects."""
        self.store.list_events.side_effect = ApplicationError(
            ProblemCode.UNAVAILABLE, "Later"
        )

        self.assertEqual(await self._all(), [])

    async def test_limit_of_streams(self) -> None:
        """One user can't hold more, and closed ones are free again."""
        self.store.list_events.return_value = [_STARTED]
        streams = [await self._follow() for _ in range(MAX_STREAMS_PER_USER)]
        for stream in streams:
            await anext(stream)

        with self.assertRaises(ApplicationError) as caught:
            await self._follow()
        self.assertEqual(caught.exception.code, ProblemCode.TOO_MANY_STREAMS)
        self.assertEqual(caught.exception.retry_after_seconds, 30)

        await streams.pop().aclose()
        streams.append(await self._follow())
        await anext(streams[-1])
        for stream in streams:
            await stream.aclose()
        self.assertEqual(self.feed.news, [])

    async def test_text_extraction(self) -> None:
        """The same stream, with the events of an extraction."""
        self.extractions.list_events.side_effect = [[_STARTED, _DONE], []]

        async with asyncio.timeout(5):
            stream = await self.live.follow_extraction(self.session, self.run_id, 0)
            events = [item async for item in stream]

        self.assertEqual(events, [_STARTED, _DONE])
        self.extractions.has_finished.assert_called_once_with(
            self.session.user_id, self.run_id
        )
        self.assertEqual(self.store.mock_calls, [])

    async def test_unknown(self) -> None:
        """A run of another kind or user is refused before the stream starts."""
        missing = ApplicationError(ProblemCode.NOT_FOUND, "Not found")
        self.store.has_finished.side_effect = missing
        self.extractions.has_finished.side_effect = missing

        for follow in (self.live.follow, self.live.follow_extraction):
            with self.subTest(follow=follow.__name__):
                with self.assertRaises(ApplicationError) as caught:
                    await follow(self.session, self.run_id, 0)
                self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)

    async def test_limit_counts_both_kinds(self) -> None:
        """Streams of runs leave less room for those of extractions."""
        self.store.list_events.return_value = [_STARTED]
        streams = [await self._follow() for _ in range(MAX_STREAMS_PER_USER)]
        for stream in streams:
            await anext(stream)

        with self.assertRaises(ApplicationError) as caught:
            await self.live.follow_extraction(self.session, self.run_id, 0)

        self.assertEqual(caught.exception.code, ProblemCode.TOO_MANY_STREAMS)
        for stream in streams:
            await stream.aclose()
