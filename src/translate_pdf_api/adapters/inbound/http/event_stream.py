"""Answers that send the events of a run while they happen."""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated

from fastapi import Header
from fastapi.responses import StreamingResponse

from ....domain.run import RunEvent
from .problems import Responses
from .schemas.run import RunEventBody

MAX_SEQUENCE = 2**31 - 1

type LastEventId = Annotated[
    int, Header(alias="Last-Event-ID", ge=0, le=MAX_SEQUENCE)
]

_MEDIA_TYPE = "text/event-stream"
STREAM_RESPONSE: Responses = {
    200: {
        "description": "The stream.",
        "content": {_MEDIA_TYPE: {"schema": {"type": "string"}}},
    }
}


def event_stream(events: AsyncGenerator[RunEvent | None]) -> StreamingResponse:
    """Send events as server-sent events, and a comment for each None."""
    return StreamingResponse(
        _write(events),
        media_type=_MEDIA_TYPE,
        # Reverse proxies would otherwise hold events back.
        headers={"X-Accel-Buffering": "no"},
    )


async def _write(events: AsyncGenerator[RunEvent | None]) -> AsyncGenerator[str]:
    async with aclosing(events):
        async for event in events:
            if event is None:
                yield ": keep-alive\n\n"
                continue
            body = RunEventBody.from_domain(event)
            yield (
                f"id: {body.sequence}\n"
                f"event: {body.type.value}\n"
                f"data: {body.model_dump_json()}\n\n"
            )
