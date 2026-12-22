"""Events as server-sent events."""

import json
import unittest
from collections.abc import AsyncGenerator

from translate_pdf_api.adapters.inbound.http.event_stream import (
    MAX_SEQUENCE,
    STREAM_RESPONSE,
    event_stream,
)
from translate_pdf_api.domain.run import RunEvent, RunEventType

from ....support.factories import event


class EventStreamTest(unittest.IsolatedAsyncioTestCase):
    """The body of a stream and its headers."""

    def setUp(self) -> None:
        """Events that tell when they are closed."""
        self.closed = False

    async def _events(self) -> AsyncGenerator[RunEvent | None]:
        try:
            yield None
            yield event(4, RunEventType.RUN_COMPLETED)
        finally:
            self.closed = True

    async def test_messages(self) -> None:
        """A comment while nothing happens, and one message for each event."""
        response = event_stream(self._events())

        parts = [str(part) async for part in response.body_iterator]

        self.assertEqual(parts[0], ": keep-alive\n\n")
        number, type_, data = parts[1].removesuffix("\n\n").split("\n")
        self.assertEqual((number, type_), ("id: 4", "event: run_completed"))
        self.assertEqual(json.loads(data.removeprefix("data: "))["sequence"], 4)
        self.assertTrue(self.closed)

    async def test_client_that_leaves(self) -> None:
        """The events are closed with the answer."""
        body = event_stream(self._events()).body_iterator
        if not isinstance(body, AsyncGenerator):
            self.fail("The body can't be closed")

        await anext(body)
        await body.aclose()

        self.assertTrue(self.closed)

    async def test_headers(self) -> None:
        """Proxies must not hold events back."""
        response = event_stream(self._events())

        self.assertEqual(response.media_type, "text/event-stream")
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        self.assertEqual(list(STREAM_RESPONSE), [200])
        self.assertEqual(MAX_SEQUENCE, 2**31 - 1)
