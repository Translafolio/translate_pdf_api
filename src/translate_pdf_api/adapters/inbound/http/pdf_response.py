"""Downloads of PDFs, and of ZIP files that hold some."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from tempfile import TemporaryFile
from typing import IO
from urllib.parse import quote

from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from ....domain.file import StreamedDownload
from .problems import Responses

PDF_MEDIA_TYPE = "application/pdf"
ZIP_MEDIA_TYPE = "application/zip"

PDF_RESPONSE: Responses = {
    200: {
        "description": "The PDF, as a download.",
        "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
    }
}

ZIP_RESPONSE: Responses = {
    200: {
        "description": "A ZIP file with PDFs, as a download.",
        "content": {ZIP_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
    }
}

PARTIAL_PDF_RESPONSE: Responses = {
    206: {
        "description": "The bytes of the PDF that the `Range` header asked for.",
        "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
    }
}

_CHUNK_BYTES = 256 * 1024


class PdfResponse(StreamingResponse):
    """Send a PDF as a download, under its name, and then free what it used."""

    def __init__(
        self,
        download: StreamedDownload,
        resources: ExitStack | None = None,
        *,
        accept_ranges: bool = False,
        media_type: str = PDF_MEDIA_TYPE,
    ) -> None:
        name = quote(download.name, safe="")
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{name}"}
        if accept_ranges:
            headers["Accept-Ranges"] = "bytes"
        part = download.part
        if part is None:
            headers["Content-Length"] = str(download.size_bytes)
        else:
            headers["Content-Length"] = str(part.length)
            headers["Content-Range"] = (
                f"bytes {part.start}-{part.end}/{download.size_bytes}"
            )
        super().__init__(
            download.chunks,
            status_code=200 if part is None else 206,
            media_type=media_type,
            headers=headers,
        )
        self._resources = resources or ExitStack()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response. The client may leave before the end."""
        with self._resources:
            await super().__call__(scope, receive, send)


@contextmanager
def on_disk(content: bytes) -> Iterator[Iterator[bytes]]:
    """Write a PDF to a nameless file, and give its pieces."""
    with TemporaryFile() as file:
        file.write(content)
        file.seek(0)
        yield read_pieces(file)


def read_pieces(file: IO[bytes]) -> Iterator[bytes]:
    """Give the rest of a file, a piece at a time."""
    while chunk := file.read(_CHUNK_BYTES):
        yield chunk
