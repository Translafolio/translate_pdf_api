"""Routes for uploaded PDFs."""

import asyncio
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from urllib.parse import unquote_to_bytes
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from .....domain.errors import ApplicationError, FieldError, ProblemCode
from .....domain.file import StoredFile, file_name_problem
from .....domain.file_filter import FileFilter, FileRunState
from ..authenticated_route import AuthenticatedRoute
from ..middleware import content_length
from ..paging import DEFAULT_LIMIT, Cursor, Limit, split_page
from ..pdf_response import (
    PARTIAL_PDF_RESPONSE,
    PDF_MEDIA_TYPE,
    PDF_RESPONSE,
    PdfResponse,
)
from ..problems import Responses, problems
from ..schemas.base import NO_CONTROL_CHARACTERS
from ..schemas.file import FileBody, FilePageBody, StorageUsageBody
from ..schemas.folder import FileMoveBody
from ..services import Services, ServicesDependency, SessionDependency

router = APIRouter(tags=["Files"], route_class=AuthenticatedRoute)

# One range of bytes, such as `bytes=0-99`, `bytes=100-` or `bytes=-500`.
_BYTE_RANGE = re.compile(r"bytes=(\d{0,18})-(\d{0,18})")

_EXISTING_FILE_RESPONSE: Responses = {
    200: {"description": "Your account already has this PDF.", "model": FileBody}
}


@router.get("/files", operation_id="listFiles", responses=problems(401, 422))
def list_files(
    session: SessionDependency,
    services: ServicesDependency,
    limit: Limit = DEFAULT_LIMIT,
    cursor: Cursor = None,
    q: Annotated[
        Annotated[str, NO_CONTROL_CHARACTERS] | None,
        Query(min_length=1, max_length=255),
    ] = None,
    status: Annotated[
        list[FileRunState] | None, Query(min_length=1, max_length=6)
    ] = None,
    folder_id: Annotated[UUID | None, Query()] = None,
    unsorted: Annotated[bool, Query()] = False,
) -> FilePageBody:
    """List the user's files, newest first, with the newest run of each."""
    file_filter = FileFilter(q, frozenset(status or ()), folder_id, unsorted)
    found = services.files.list_files(session.user_id, limit + 1, cursor, file_filter)
    page, next_cursor = split_page(found, limit)
    return FilePageBody(
        items=_describe(services, session.user_id, page), next_cursor=next_cursor
    )


@router.get(
    "/users/me/usage",
    operation_id="getStorageUsage",
    tags=["Account"],
    responses=problems(401),
)
def get_storage_usage(
    session: SessionDependency, services: ServicesDependency
) -> StorageUsageBody:
    """Show what the user stores, and the limits of their quota."""
    return StorageUsageBody.from_domain(services.files.usage(session.user_id))


@router.post(
    "/files",
    operation_id="uploadFile",
    status_code=201,
    responses=_EXISTING_FILE_RESPONSE | problems(401, 409, 413, 415, 422),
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
    if is_new:
        return FileBody.from_domain(file, None, 0)
    response.status_code = 200
    described = await asyncio.to_thread(_describe, services, session.user_id, [file])
    return described[0]


@router.get("/files/{file_id}", operation_id="getFile", responses=problems(401, 404))
def get_file(
    file_id: UUID, session: SessionDependency, services: ServicesDependency
) -> FileBody:
    """Show a file."""
    return _describe(
        services, session.user_id, [services.files.get(session.user_id, file_id)]
    )[0]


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


@router.put(
    "/files/{file_id}/folder",
    operation_id="moveFile",
    tags=["Folders"],
    responses=problems(401, 404, 413, 422),
)
def move_file(
    file_id: UUID,
    body: FileMoveBody,
    session: SessionDependency,
    services: ServicesDependency,
) -> FileBody:
    """Move a file to a folder, or out of its folder."""
    services.folders.move_file(session.user_id, file_id, body.folder_id)
    return get_file(file_id, session, services)


@router.get(
    "/files/{file_id}/content",
    operation_id="downloadFile",
    response_class=Response,
    responses=PDF_RESPONSE | PARTIAL_PDF_RESPONSE | problems(401, 404, 422),
)
def download_file(
    file_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
    byte_range: Annotated[
        str | None, Header(alias="range", min_length=1, max_length=64)
    ] = None,
) -> Response:
    """Download the original PDF, or one range of its bytes."""
    download = services.files.download(
        session.user_id, file_id, _read_range(byte_range)
    )
    return PdfResponse(download, accept_ranges=True)


_THUMBNAIL_MEDIA_TYPE = "image/jpeg"

_THUMBNAIL_RESPONSE: Responses = {
    200: {
        "description": "The picture.",
        "content": {
            _THUMBNAIL_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
        },
    }
}


@router.get(
    "/files/{file_id}/thumbnail",
    operation_id="getFileThumbnail",
    response_class=Response,
    responses=_THUMBNAIL_RESPONSE | problems(401, 404),
)
async def get_file_thumbnail(
    file_id: UUID, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Get a picture of the original's first page."""
    image = await services.files.thumbnail(session.user_id, file_id)
    return Response(image, media_type=_THUMBNAIL_MEDIA_TYPE)


def _describe(
    services: Services, user_id: UUID, files: list[StoredFile]
) -> list[FileBody]:
    file_ids = [file.id for file in files]
    latest = services.runs.latest_runs(user_id, file_ids)
    translated = services.runs.translated_pages(user_id, file_ids)
    return [
        FileBody.from_domain(file, latest.get(file.id), translated.get(file.id, 0))
        for file in files
    ]


def _read_range(value: str | None) -> tuple[int | None, int | None] | None:
    """Read one byte range. Others, and several ranges, mean the whole PDF."""
    match = None if value is None else _BYTE_RANGE.fullmatch(value.strip())
    if match is None or match.group(0) == "bytes=-":
        return None
    first, last = match.groups()
    return (int(first) if first else None, int(last) if last else None)


def _read_name(value: str) -> str:
    try:
        name = unquote_to_bytes(value).decode("utf-8").strip()
    except UnicodeError:
        raise _invalid_name("Percent-encode the name as UTF-8") from None
    problem = file_name_problem(name)
    if problem is not None:
        raise _invalid_name(problem)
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
