"""PDF downloads."""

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

PDF_RESPONSE: Responses = {
    200: {
        "description": "The PDF, as a download.",
        "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
    }
}

_CHUNK_BYTES = 256 * 1024


class PdfResponse(StreamingResponse):
    """Send a PDF as a download, under its name, and then free what it used."""

    def __init__(
        self, download: StreamedDownload, resources: ExitStack | None = None
    ) -> None:
        name = quote(download.name, safe="")
        super().__init__(
            download.chunks,
            media_type=PDF_MEDIA_TYPE,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
                "Content-Length": str(download.size_bytes),
            },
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
        yield _read(file)


def _read(file: IO[bytes]) -> Iterator[bytes]:
    while chunk := file.read(_CHUNK_BYTES):
        yield chunk
