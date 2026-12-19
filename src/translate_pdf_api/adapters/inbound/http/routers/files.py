"""Routes for uploaded PDFs."""

import asyncio
import unicodedata
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from urllib.parse import unquote_to_bytes
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from .....domain.errors import ApplicationError, FieldError, ProblemCode
from ..middleware import content_length
from ..paging import DEFAULT_LIMIT, Cursor, Limit, split_page
from ..pdf_response import PDF_MEDIA_TYPE, PDF_RESPONSE, PdfResponse
from ..problems import Responses, problems
from ..schemas.file import FileBody, FilePageBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Files"])

_MAX_NAME_LENGTH = 255
_EXISTING_FILE_RESPONSE: Responses = {
    200: {"description": "Your account already has this PDF.", "model": FileBody}
}


@router.get("/files", operation_id="listFiles", responses=problems(401, 422))
def list_files(
    session: SessionDependency,
    services: ServicesDependency,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> FilePageBody:
    """List the user's files, newest first."""
    found = services.files.list_files(session.user_id, limit + 1, cursor)
    page, next_cursor = split_page(found, limit)
    return FilePageBody(
        items=[FileBody.from_domain(file) for file in page], next_cursor=next_cursor
    )


@router.post(
    "/files",
    operation_id="uploadFile",
    status_code=201,
    responses=_EXISTING_FILE_RESPONSE | problems(401, 413, 415, 422),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload_file(
    request: Request,
    response: Response,
    session: SessionDependency,
    services: ServicesDependency,
    x_file_name: Annotated[str, Header(min_length=1, max_length=1024)],
) -> FileBody:
    """Check and store a PDF, unless the user already has it."""
    media_type = request.headers.get("content-type", "").partition(";")[0].strip()
    if media_type.casefold() != PDF_MEDIA_TYPE:
        raise ApplicationError(
            ProblemCode.UNSUPPORTED_MEDIA_TYPE, "Send the PDF as application/pdf"
        )
    name = _read_name(x_file_name)
    if (content_length(request.headers) or 0) > services.max_upload_bytes:
        raise _too_large(services.max_upload_bytes)
    # The PDF stays on disk, as several large ones would not fit in memory.
    with (
        services.spool.reserve(session.user_id),
        NamedTemporaryFile(suffix=".pdf") as body,
    ):
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > services.max_upload_bytes:
                raise _too_large(services.max_upload_bytes)
            body.write(chunk)
        await asyncio.to_thread(body.flush)
        async with services.upload_slots:
            file, is_new = await services.files.upload(
                session.user_id, name, Path(body.name)
            )
    if not is_new:
        response.status_code = 200
    return FileBody.from_domain(file)


@router.get("/files/{file_id}", operation_id="getFile", responses=problems(401, 404))
def get_file(
    file_id: UUID, session: SessionDependency, services: ServicesDependency
) -> FileBody:
    """Show a file."""
    return FileBody.from_domain(services.files.get(session.user_id, file_id))


@router.delete(
    "/files/{file_id}",
    operation_id="deleteFile",
    status_code=204,
    responses=problems(401, 404, 409),
)
def delete_file(
    file_id: UUID, session: SessionDependency, services: ServicesDependency
) -> None:
    """Delete a file and its runs."""
    services.files.delete(session.user_id, file_id)


@router.get(
    "/files/{file_id}/content",
    operation_id="downloadFile",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404),
)
def download_file(
    file_id: UUID, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Download the original PDF."""
    return PdfResponse(services.files.download(session.user_id, file_id))


def _read_name(value: str) -> str:
    try:
        name = unquote_to_bytes(value).decode("utf-8").strip()
    except UnicodeError:
        raise _invalid_name("Percent-encode the name as UTF-8") from None
    if not 1 <= len(name) <= _MAX_NAME_LENGTH:
        raise _invalid_name(f"Use 1 to {_MAX_NAME_LENGTH} characters")
    if any(
        character in "/\\" or unicodedata.category(character) == "Cc"
        for character in name
    ):
        raise _invalid_name("Slashes and control characters are not allowed")
    return name


def _invalid_name(message: str) -> ApplicationError:
    return ApplicationError(
        ProblemCode.INVALID_REQUEST,
        "The request is invalid",
        errors=(FieldError("X-File-Name", message),),
    )


def _too_large(limit: int) -> ApplicationError:
    return ApplicationError(
        ProblemCode.FILE_TOO_LARGE,
        f"The PDF must be at most {limit // (1024 * 1024)} MiB",
    )
