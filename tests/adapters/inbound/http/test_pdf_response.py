"""PDF downloads."""

import unittest
from contextlib import ExitStack

from fastapi import FastAPI
from fastapi.testclient import TestClient

from translate_pdf_api.adapters.inbound.http.pdf_response import (
    PDF_MEDIA_TYPE,
    PDF_RESPONSE,
    PdfResponse,
    on_disk,
)
from translate_pdf_api.domain.file import StreamedDownload


class PdfResponseTest(unittest.TestCase):
    """The headers of a download, and its resources."""

    def test_download(self) -> None:
        """The name is encoded, and resources are freed after sending."""
        freed: list[bool] = []
        resources = ExitStack()
        resources.callback(freed.append, True)
        app = FastAPI()
        download = StreamedDownload('ñ "a".pdf', 4, iter([b"%P", b"DF"]))
        app.add_api_route("/", lambda: PdfResponse(download, resources))

        response = TestClient(app).get("/")

        self.assertEqual(response.content, b"%PDF")
        self.assertEqual(response.headers["content-type"], PDF_MEDIA_TYPE)
        self.assertEqual(response.headers["content-length"], "4")
        self.assertEqual(
            response.headers["content-disposition"],
            "attachment; filename*=UTF-8''%C3%B1%20%22a%22.pdf",
        )
        self.assertEqual(freed, [True])

    def test_without_resources(self) -> None:
        """Nothing to free is fine."""
        app = FastAPI()
        app.add_api_route(
            "/", lambda: PdfResponse(StreamedDownload("a.pdf", 1, iter([b"a"])))
        )

        self.assertEqual(TestClient(app).get("/").content, b"a")

    def test_contract(self) -> None:
        """A download is binary PDF."""
        self.assertEqual(
            PDF_RESPONSE[200]["content"],
            {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        )


class OnDiskTest(unittest.TestCase):
    """A result waits in a file."""

    def test_pieces(self) -> None:
        """Large files are read in pieces of 256 KiB."""
        content = b"a" * (256 * 1024 + 1)

        with on_disk(content) as chunks:
            pieces = list(chunks)

        self.assertEqual([len(piece) for piece in pieces], [256 * 1024, 1])
        self.assertEqual(b"".join(pieces), content)
