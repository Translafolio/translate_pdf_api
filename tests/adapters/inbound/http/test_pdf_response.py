"""PDF downloads."""

import unittest
from contextlib import ExitStack

from fastapi import FastAPI
from fastapi.testclient import TestClient

from translate_pdf_api.adapters.inbound.http.pdf_response import (
    PARTIAL_PDF_RESPONSE,
    PDF_MEDIA_TYPE,
    PDF_RESPONSE,
    ZIP_MEDIA_TYPE,
    ZIP_RESPONSE,
    PdfResponse,
    on_disk,
)
from translate_pdf_api.domain.file import ByteRange, StreamedDownload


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

        self.assertEqual((response.status_code, response.content), (200, b"%PDF"))
        self.assertEqual(response.headers["content-type"], PDF_MEDIA_TYPE)
        self.assertEqual(response.headers["content-length"], "4")
        self.assertEqual(
            response.headers["content-disposition"],
            "attachment; filename*=UTF-8''%C3%B1%20%22a%22.pdf",
        )
        self.assertNotIn("accept-ranges", response.headers)
        self.assertNotIn("content-range", response.headers)
        self.assertEqual(freed, [True])

    def test_ranges_accepted(self) -> None:
        """A whole PDF says that parts of it can be asked for."""
        app = FastAPI()
        download = StreamedDownload("a.pdf", 4, iter([b"%PDF"]))
        app.add_api_route("/", lambda: PdfResponse(download, accept_ranges=True))

        response = TestClient(app).get("/")

        self.assertEqual((response.status_code, response.content), (200, b"%PDF"))
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertEqual(response.headers["content-length"], "4")
        self.assertNotIn("content-range", response.headers)

    def test_part(self) -> None:
        """The length is that of the part, next to its place in the whole PDF."""
        app = FastAPI()
        download = StreamedDownload("a.pdf", 5000, iter([b"PD"]), ByteRange(1, 2))
        app.add_api_route("/", lambda: PdfResponse(download, accept_ranges=True))

        response = TestClient(app).get("/")

        self.assertEqual((response.status_code, response.content), (206, b"PD"))
        self.assertEqual(response.headers["content-type"], PDF_MEDIA_TYPE)
        self.assertEqual(response.headers["content-length"], "2")
        self.assertEqual(response.headers["content-range"], "bytes 1-2/5000")
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertEqual(
            response.headers["content-disposition"],
            "attachment; filename*=UTF-8''a.pdf",
        )

    def test_zip(self) -> None:
        """A ZIP file is sent in the same way."""
        app = FastAPI()
        download = StreamedDownload("a.zip", 2, iter([b"PK"]))
        app.add_api_route("/", lambda: PdfResponse(download, media_type=ZIP_MEDIA_TYPE))

        response = TestClient(app).get("/")

        self.assertEqual((response.status_code, response.content), (200, b"PK"))
        self.assertEqual(response.headers["content-type"], "application/zip")

    def test_without_resources(self) -> None:
        """Nothing to free is fine."""
        app = FastAPI()
        app.add_api_route(
            "/", lambda: PdfResponse(StreamedDownload("a.pdf", 1, iter([b"a"])))
        )

        self.assertEqual(TestClient(app).get("/").content, b"a")

    def test_contract(self) -> None:
        """A download is binary PDF, whole or in part."""
        for content in (
            PDF_RESPONSE[200]["content"],
            PARTIAL_PDF_RESPONSE[206]["content"],
        ):
            self.assertEqual(
                content,
                {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
            )
        self.assertEqual(
            ZIP_RESPONSE[200]["content"],
            {ZIP_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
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
