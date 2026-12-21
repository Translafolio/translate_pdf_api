"""Routes for runs, their events and their results."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import ExitStack, aclosing
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import StreamingResponse

from .....domain.file import StreamedDownload
from .....domain.run import RunEvent
from ..authenticated_route import AuthenticatedRoute
from ..paging import DEFAULT_LIMIT, Cursor, Limit, split_page
from ..pdf_response import PDF_RESPONSE, PdfResponse, on_disk
from ..problems import Responses, problems
from ..schemas.run import RunBody, RunEventBody, RunOptionsBody, RunPageBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Runs"], route_class=AuthenticatedRoute)

_STREAM_MEDIA_TYPE = "text/event-stream"
_STREAM_RESPONSE: Responses = {
    200: {
        "description": "The stream.",
        "content": {_STREAM_MEDIA_TYPE: {"schema": {"type": "string"}}},
    }
}
_EXISTING_RUN_RESPONSE: Responses = {
    200: {
        "description": "The same run is already queued or running.",
        "model": RunBody,
    }
}
_MAX_SEQUENCE = 2**31 - 1


@router.post(
    "/files/{file_id}/runs",
    operation_id="createRun",
    status_code=202,
    responses=_EXISTING_RUN_RESPONSE | problems(401, 404, 409, 413, 422),
)
def create_run(
    file_id: UUID,
    body: RunOptionsBody,
    response: Response,
    session: SessionDependency,
    services: ServicesDependency,
) -> RunBody:
    """Queue the translation of a file, unless the same run is unfinished."""
    run, is_new = services.runs.start(
        session.user_id,
        file_id,
        body.to_domain(),
        None if body.llm is None else body.llm.to_domain(),
    )
    if not is_new:
        response.status_code = 200
    return RunBody.from_domain(run)


@router.get("/runs", operation_id="listRuns", responses=problems(401, 422))
def list_runs(
    session: SessionDependency,
    services: ServicesDependency,
    file_id: Annotated[UUID | None, Query()] = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> RunPageBody:
    """List the user's runs, newest first."""
    found = services.runs.list_runs(session.user_id, file_id, limit + 1, cursor)
    page, next_cursor = split_page(found, limit)
    return RunPageBody(
        items=[RunBody.from_domain(run) for run in page], next_cursor=next_cursor
    )


@router.get("/runs/{run_id}", operation_id="getRun", responses=problems(401, 404))
def get_run(
    run_id: UUID, session: SessionDependency, services: ServicesDependency
) -> RunBody:
    """Show a run and the progress of its steps."""
    return RunBody.from_domain(services.runs.get(session.user_id, run_id))


@router.post(
    "/runs/{run_id}/cancel",
    operation_id="cancelRun",
    status_code=202,
    responses=problems(401, 404, 409),
)
def cancel_run(
    run_id: UUID, session: SessionDependency, services: ServicesDependency
) -> RunBody:
    """Cancel a run."""
    return RunBody.from_domain(services.runs.cancel(session.user_id, run_id))


@router.get(
    "/runs/{run_id}/events",
    operation_id="listRunEvents",
    responses=problems(401, 404, 422),
)
def list_run_events(
    run_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
    after: Annotated[int, Query(ge=0, le=_MAX_SEQUENCE)] = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> list[RunEventBody]:
    """List what happened in a run, oldest first."""
    events = services.runs.events(session.user_id, run_id, after, limit)
    return [RunEventBody.from_domain(event) for event in events]


@router.get(
    "/runs/{run_id}/events/stream",
    operation_id="streamRunEvents",
    response_class=StreamingResponse,
    responses=_STREAM_RESPONSE | problems(401, 404, 422, 429),
)
async def stream_run_events(
    run_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
    last_event_id: Annotated[
        int, Header(alias="Last-Event-ID", ge=0, le=_MAX_SEQUENCE)
    ] = 0,
) -> StreamingResponse:
    """Follow a run live."""
    events = await services.live.follow(session, run_id, last_event_id)
    return StreamingResponse(
        _write_stream(events),
        media_type=_STREAM_MEDIA_TYPE,
        # Reverse proxies would otherwise hold events back.
        headers={"X-Accel-Buffering": "no"},
    )


@router.get(
    "/runs/{run_id}/result",
    operation_id="downloadRunResult",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404, 409),
)
async def download_run_result(
    run_id: UUID, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Download the translated PDF."""
    with ExitStack() as resources:
        resources.enter_context(services.spool.reserve(session.user_id))
        # The SDK returns the whole PDF. It waits on disk while the client reads it.
        async with services.result_slots:
            result = await asyncio.to_thread(
                services.runs.result, session.user_id, run_id
            )
            size_bytes = len(result.content)
            chunks = await asyncio.to_thread(
                resources.enter_context, on_disk(result.content)
            )
            name = result.name
            del result
        return PdfResponse(
            StreamedDownload(name, size_bytes, chunks), resources.pop_all()
        )


async def _write_stream(events: AsyncGenerator[RunEvent | None]) -> AsyncGenerator[str]:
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
