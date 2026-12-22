"""Routes for text extractions, their events and the text they read."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse

from ..authenticated_route import AuthenticatedRoute
from ..event_stream import STREAM_RESPONSE, LastEventId, event_stream
from ..paging import DEFAULT_LIMIT, Cursor, Limit, split_page
from ..problems import Responses, problems
from ..schemas.text_extraction import (
    ExtractedPageBody,
    TextExtractionBody,
    TextExtractionOptionsBody,
    TextExtractionPageBody,
)
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Text extraction"], route_class=AuthenticatedRoute)

_EXISTING_EXTRACTION_RESPONSE: Responses = {
    200: {
        "description": "The same extraction is already queued or running.",
        "model": TextExtractionBody,
    }
}
_MAX_PAGE = 1500


@router.post(
    "/files/{file_id}/text-extractions",
    operation_id="createTextExtraction",
    status_code=202,
    responses=_EXISTING_EXTRACTION_RESPONSE | problems(401, 404, 409, 413, 422),
)
def create_text_extraction(
    file_id: UUID,
    body: TextExtractionOptionsBody,
    response: Response,
    session: SessionDependency,
    services: ServicesDependency,
) -> TextExtractionBody:
    """Queue the reading of a file, unless the same extraction is unfinished."""
    extraction, is_new = services.text_extractions.start(
        session.user_id, file_id, body.to_domain()
    )
    if not is_new:
        response.status_code = 200
    return TextExtractionBody.from_domain(extraction)


@router.get(
    "/text-extractions",
    operation_id="listTextExtractions",
    responses=problems(401, 422),
)
def list_text_extractions(
    session: SessionDependency,
    services: ServicesDependency,
    file_id: Annotated[UUID | None, Query()] = None,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> TextExtractionPageBody:
    """List the user's text extractions, newest first."""
    found = services.text_extractions.list_extractions(
        session.user_id, file_id, limit + 1, cursor
    )
    page, next_cursor = split_page(found, limit)
    return TextExtractionPageBody(
        items=[TextExtractionBody.from_domain(extraction) for extraction in page],
        next_cursor=next_cursor,
    )


@router.get(
    "/text-extractions/{extraction_id}",
    operation_id="getTextExtraction",
    responses=problems(401, 404),
)
def get_text_extraction(
    extraction_id: UUID, session: SessionDependency, services: ServicesDependency
) -> TextExtractionBody:
    """Show a text extraction and its progress."""
    return TextExtractionBody.from_domain(
        services.text_extractions.get(session.user_id, extraction_id)
    )


@router.post(
    "/text-extractions/{extraction_id}/cancel",
    operation_id="cancelTextExtraction",
    status_code=202,
    responses=problems(401, 404, 409),
)
def cancel_text_extraction(
    extraction_id: UUID, session: SessionDependency, services: ServicesDependency
) -> TextExtractionBody:
    """Cancel a text extraction."""
    return TextExtractionBody.from_domain(
        services.text_extractions.cancel(session.user_id, extraction_id)
    )


@router.delete(
    "/text-extractions/{extraction_id}",
    operation_id="deleteTextExtraction",
    status_code=204,
    responses=problems(401, 404, 409),
)
def delete_text_extraction(
    extraction_id: UUID, session: SessionDependency, services: ServicesDependency
) -> None:
    """Delete a text extraction and its text. The file stays."""
    services.text_extractions.delete(session.user_id, extraction_id)


@router.get(
    "/text-extractions/{extraction_id}/events/stream",
    operation_id="streamTextExtractionEvents",
    response_class=StreamingResponse,
    responses=STREAM_RESPONSE | problems(401, 404, 422, 429),
)
async def stream_text_extraction_events(
    extraction_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
    last_event_id: LastEventId = 0,
) -> StreamingResponse:
    """Follow a text extraction live."""
    return event_stream(
        await services.live.follow_extraction(session, extraction_id, last_event_id)
    )


@router.get(
    "/text-extractions/{extraction_id}/pages",
    operation_id="listExtractedPages",
    responses=problems(401, 404, 409, 422),
)
def list_extracted_pages(
    extraction_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
    after: Annotated[int, Query(ge=0, le=_MAX_PAGE)] = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> list[ExtractedPageBody]:
    """List the text that was read, in page order."""
    pages = services.text_extractions.pages(
        session.user_id, extraction_id, after, limit
    )
    return [ExtractedPageBody.from_domain(page) for page in pages]
