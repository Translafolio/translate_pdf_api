"""PDF downloads."""

from urllib.parse import quote

from fastapi import Response

from ....domain.file import Download
from .problems import Responses

PDF_MEDIA_TYPE = "application/pdf"

PDF_RESPONSE: Responses = {
    200: {
        "description": "The PDF, as a download.",
        "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
    }
}


def send_pdf(download: Download) -> Response:
    """Send a PDF as a download, under its name."""
    name = quote(download.name, safe="")
    return Response(
        download.content,
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
    )
