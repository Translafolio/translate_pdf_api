"""Routes for tools that change PDFs and store nothing."""

import asyncio
import os
from collections.abc import Coroutine
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from .....domain.file import StreamedDownload
from .....domain.tools import MAX_IMAGES, MAX_MERGED_PDFS, ToolRequest
from .....domain.user import Session
from ..authenticated_route import AuthenticatedRoute
from ..pdf_response import (
    PDF_MEDIA_TYPE,
    PDF_RESPONSE,
    ZIP_MEDIA_TYPE,
    ZIP_RESPONSE,
    PdfResponse,
    read_pieces,
)
from ..problems import problems
from ..schemas.tools import (
    ArrangeOptionsBody,
    CompressOptionsBody,
    ImagesToPdfOptionsBody,
    MergeOptionsBody,
    RotateOptionsBody,
    SplitOptionsBody,
    ToolOptionsBody,
)
from ..services import Services, ServicesDependency, SessionDependency
from ..tool_form import FORM_MEDIA_TYPE, read_tool_form

router = APIRouter(tags=["Tools"], route_class=AuthenticatedRoute)

_MERGE = "/tools/merge"
_SPLIT = "/tools/split"
_COMPRESS = "/tools/compress"
_ROTATE = "/tools/rotate"
_ARRANGE = "/tools/arrange"
_IMAGES_TO_PDF = "/tools/images-to-pdf"
PATHS = (_MERGE, _SPLIT, _COMPRESS, _ROTATE, _ARRANGE, _IMAGES_TO_PDF)

type _Json = dict[str, _Json] | list[_Json] | str | int | float | bool | None
type _Definitions = dict[str, dict[str, _Json]]

# The client has left, so nobody reads this.
_CLIENT_CLOSED_REQUEST = 499


def _form(
    options: type[ToolOptionsBody], max_files: int, min_files: int = 0
) -> dict[str, _Json]:
    """Describe a form that FastAPI does not read, with the schema of its options."""
    schema = options.model_json_schema()
    definitions: _Definitions = schema.pop("$defs")
    files: _Json = {
        "type": "array",
        "minItems": min_files,
        "maxItems": max_files,
        "items": {"type": "string", "format": "binary"},
    }
    return {
        "requestBody": {
            "required": True,
            "content": {
                FORM_MEDIA_TYPE: {
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["options", "files"] if min_files else ["options"],
                        "properties": {
                            "options": _inline(schema, definitions),
                            "files": files,
                        },
                    },
                    "encoding": {"options": {"contentType": "application/json"}},
                }
            },
        }
    }


def _inline(value: _Json, definitions: _Definitions) -> _Json:
    """Replace references, as FastAPI would not add what they lead to."""
    if isinstance(value, list):
        return [_inline(item, definitions) for item in value]
    if not isinstance(value, dict):
        return value
    schema = {
        key: _inline(item, definitions) for key, item in value.items() if key != "$ref"
    }
    if "$ref" not in value:
        return schema
    name = str(value["$ref"]).removeprefix("#/$defs/")
    return _inline(definitions[name] | schema, definitions)


@router.post(
    _MERGE,
    operation_id="mergePdfs",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404, 413, 415, 422),
    openapi_extra=_form(MergeOptionsBody, MAX_MERGED_PDFS),
)
async def merge_pdfs(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Join PDFs into one."""
    return await _use_tool(
        request, session, services, MergeOptionsBody, MAX_MERGED_PDFS, "merged.pdf"
    )


@router.post(
    _SPLIT,
    operation_id="splitPdf",
    response_class=Response,
    responses=ZIP_RESPONSE | problems(401, 404, 413, 415, 422),
    openapi_extra=_form(SplitOptionsBody, 1),
)
async def split_pdf(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Cut a PDF into several, in a ZIP file."""
    return await _use_tool(
        request, session, services, SplitOptionsBody, 1, "split.zip", ZIP_MEDIA_TYPE
    )


@router.post(
    _COMPRESS,
    operation_id="compressPdf",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404, 413, 415, 422),
    openapi_extra=_form(CompressOptionsBody, 1),
)
async def compress_pdf(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Make a PDF smaller."""
    return await _use_tool(
        request, session, services, CompressOptionsBody, 1, "compressed.pdf"
    )


@router.post(
    _ROTATE,
    operation_id="rotatePdf",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404, 413, 415, 422),
    openapi_extra=_form(RotateOptionsBody, 1),
)
async def rotate_pdf(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Turn pages."""
    return await _use_tool(
        request, session, services, RotateOptionsBody, 1, "rotated.pdf"
    )


@router.post(
    _ARRANGE,
    operation_id="arrangePdf",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 404, 413, 415, 422),
    openapi_extra=_form(ArrangeOptionsBody, 1),
)
async def arrange_pdf(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Choose and order pages."""
    return await _use_tool(
        request, session, services, ArrangeOptionsBody, 1, "arranged.pdf"
    )


@router.post(
    _IMAGES_TO_PDF,
    operation_id="createPdfFromImages",
    response_class=Response,
    responses=PDF_RESPONSE | problems(401, 413, 415, 422),
    openapi_extra=_form(ImagesToPdfOptionsBody, MAX_IMAGES, min_files=1),
)
async def create_pdf_from_images(
    request: Request, session: SessionDependency, services: ServicesDependency
) -> Response:
    """Make a PDF from pictures."""
    return await _use_tool(
        request, session, services, ImagesToPdfOptionsBody, MAX_IMAGES, "images.pdf"
    )


async def _use_tool(
    request: Request,
    session: Session,
    services: Services,
    options: type[ToolOptionsBody],
    max_files: int,
    name: str,
    media_type: str = PDF_MEDIA_TYPE,
) -> Response:
    """Read the form, make the new file and send it."""
    with ExitStack() as resources:
        resources.enter_context(services.spool.reserve(session.user_id))
        # It has no name, so it is gone once it is closed.
        result = resources.enter_context(TemporaryFile())
        try:
            with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
                form = await read_tool_form(
                    request, Path(directory), max_files, services.max_upload_bytes
                )
                work = _read_options(options, form.options)
                await _while_connected(
                    request,
                    services.tools.run(session.user_id, work, form.files, result),
                )
        except ClientDisconnect:
            return Response(status_code=_CLIENT_CLOSED_REQUEST)
        size_bytes = result.seek(0, os.SEEK_END)
        result.seek(0)
        return PdfResponse(
            StreamedDownload(name, size_bytes, read_pieces(result)),
            resources.pop_all(),
            media_type=media_type,
        )


def _read_options(options: type[ToolOptionsBody], content: bytes) -> ToolRequest:
    try:
        return options.model_validate_json(content).to_domain()
    except ValidationError as error:
        raise RequestValidationError(
            [
                {**detail, "loc": ("body", "options", *detail["loc"])}
                for detail in error.errors(include_context=False, include_input=False)
            ]
        ) from None


async def _while_connected(
    request: Request, work: Coroutine[object, object, None]
) -> None:
    """Do the work, but cancel it when the client leaves."""
    working = asyncio.create_task(work)
    leaving = asyncio.create_task(_wait_until_gone(request))
    try:
        await asyncio.wait((working, leaving), return_when=asyncio.FIRST_COMPLETED)
    finally:
        working.cancel()
        leaving.cancel()
        # The work still has to stop its process and to remove its files.
        await asyncio.wait((working, leaving))
    if working.cancelled():
        raise ClientDisconnect
    working.result()


async def _wait_until_gone(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass
