"""Routes for tools that store nothing."""

import asyncio
import json
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import IO
from unittest.mock import patch
from uuid import UUID, uuid7

from fastapi import Request
from httpx2 import Response
from starlette.types import Message, Scope

from translate_pdf_api.adapters.inbound.http.app import API_PREFIX
from translate_pdf_api.adapters.inbound.http.routers import tools
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode, not_found
from translate_pdf_api.domain.tools import (
    ArrangePdf,
    Compression,
    CompressPdf,
    ImagesToPdf,
    MergePdfs,
    PageMargin,
    PageOrientation,
    PageRange,
    PageSize,
    PdfTool,
    RotatePdf,
    SplitPdf,
    ToolRequest,
)

from .....support.api import AUTHORIZATION, MAX_UPLOAD_BYTES, ApiTestCase

_SENT: dict[str, object] = {"file_id": None}
_ROTATE: dict[str, object] = {"input": _SENT, "quarter_turns": 1}


class ToolRoutesTest(ApiTestCase):
    """A use case that joins the files it gets."""

    def setUp(self) -> None:
        """Remember the work, and keep temporary files where they can be counted."""
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        place = patch.object(tempfile, "tempdir", directory.name)
        place.start()
        self.addCleanup(place.stop)
        self.work: list[ToolRequest] = []
        self.tools.run.side_effect = self._run

    async def _run(
        self,
        user_id: UUID,
        request: ToolRequest,
        uploads: Sequence[Path],
        result: IO[bytes],
    ) -> None:
        self.assertEqual(user_id, self.session.user_id)
        self.work.append(request)
        for upload in uploads:
            result.write(upload.read_bytes())

    def _assert_nothing_left(self) -> None:
        """Check that no file is left and that the user can start again."""
        self.assertEqual(list(self.directory.iterdir()), [])
        with self.app.state.services.spool.reserve(self.session.user_id):
            pass

    def _send(
        self, tool: str, options: object, *files: bytes, token: bool = True
    ) -> Response:
        content = options if isinstance(options, bytes) else json.dumps(options)
        return self.client.post(
            f"/v1/tools/{tool}",
            files=[
                ("options", (None, content, "application/json")),
                *(("files", ("private.pdf", file)) for file in files),
            ],
            headers=AUTHORIZATION if token else {},
        )

    def test_every_tool(self) -> None:
        """Its options reach the use case, and the new file has a fixed name."""
        file_id = uuid7()
        one = (None,)
        cases: tuple[
            tuple[str, dict[str, object], PdfTool, tuple[UUID | None, ...], str], ...
        ] = (
            (
                "merge",
                {"inputs": [_SENT, {"file_id": str(file_id)}]},
                MergePdfs(),
                (None, file_id),
                "merged.pdf",
            ),
            (
                "split",
                {"input": _SENT, "ranges": [{"first": 1, "last": 2}]},
                SplitPdf((PageRange(1, 2),)),
                one,
                "split.zip",
            ),
            (
                "compress",
                {"input": _SENT},
                CompressPdf(Compression.MEDIUM),
                one,
                "compressed.pdf",
            ),
            ("rotate", _ROTATE, RotatePdf(1, None), one, "rotated.pdf"),
            (
                "arrange",
                {"input": _SENT, "pages": [2, 1]},
                ArrangePdf((2, 1)),
                one,
                "arranged.pdf",
            ),
            (
                "images-to-pdf",
                {"images": [{}]},
                ImagesToPdf(
                    PageSize.A4, PageOrientation.PORTRAIT, PageMargin.SMALL, (0,)
                ),
                one,
                "images.pdf",
            ),
        )
        for tool, options, expected, inputs, name in cases:
            with self.subTest(tool=tool):
                content = b"a" * (300 * 1024)

                response = self._send(tool, options, content)

                self.assertEqual(response.status_code, 200, response.text[:200])
                self.assertEqual(response.content, content)
                self.assertEqual(self.work[-1], ToolRequest(expected, inputs))
                self.assertEqual(
                    response.headers["content-disposition"],
                    f"attachment; filename*=UTF-8''{name}",
                )
                self.assertEqual(
                    response.headers["content-type"],
                    "application/zip" if tool == "split" else "application/pdf",
                )
                self.assertEqual(response.headers["content-length"], str(len(content)))
                self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                self._assert_nothing_left()

    def test_paths(self) -> None:
        """Every route is named, so that it may take large bodies."""
        self.assertEqual(
            sorted(f"{API_PREFIX}{path}" for path in tools.PATHS),
            sorted(path for path in self.app.openapi()["paths"] if "/tools/" in path),
        )

    def test_without_a_token(self) -> None:
        """Nothing of the body is read."""

        def body() -> Iterator[bytes]:
            read.append(True)
            yield b"a"

        read: list[bool] = []
        for tool in tools.PATHS:
            with self.subTest(tool=tool):
                response = self.client.post(f"/v1{tool}", content=body())
                self.assert_problem(response, 401, "unauthenticated")
        self.assertEqual(read, [])
        self.assert_problem(
            self._send("rotate", _ROTATE, b"a", token=False), 401, "unauthenticated"
        )
        self.tools.run.assert_not_called()

    def test_invalid_options(self) -> None:
        """Each problem is named by its place in the options."""
        for options, field in (
            (b"", "options"),
            (b"{", "options"),
            (b"[" * 10_000, "options"),
            (b'{"\\ud800": 1}', "options"),
            (b'{"\xff": 1}', "options"),
            (b"[]", "options"),
            ({"quarter_turns": 1}, "options.input"),
            (_ROTATE | {"pages": [1, 1]}, "options.pages"),
            (_ROTATE | {"input": {"file_id": "secret"}}, "options.input.file_id"),
            (_ROTATE | {"more": "secret"}, "options.more"),
        ):
            with self.subTest(options=options):
                response = self._send("rotate", options, b"a")
                body = self.assert_problem(response, 422, "invalid_request")
                errors = body["errors"]
                if not isinstance(errors, list):
                    self.fail("No errors")
                self.assertEqual([error["field"] for error in errors], [field])
                self.assertNotIn("secret", response.text)
        self.tools.run.assert_not_called()
        self._assert_nothing_left()

    def test_too_many_files(self) -> None:
        """Each tool has its own limit."""
        for tool, limit in (("merge", 20), ("rotate", 1), ("images-to-pdf", 100)):
            with self.subTest(tool=tool):
                response = self._send(tool, {}, *[b"a"] * (limit + 1))
                body = self.assert_problem(response, 422, "invalid_request")
                self.assertEqual(
                    body["errors"],
                    [{"field": "files", "message": f"Send at most {limit}"}],
                )
        self._assert_nothing_left()

    def test_media_type(self) -> None:
        """Only a form."""
        response = self.client.post(
            "/v1/tools/merge", json={"inputs": []}, headers=AUTHORIZATION
        )

        self.assert_problem(response, 415, "unsupported_media_type")

    def test_too_large(self) -> None:
        """Also when the length is not announced."""
        response = self._send("rotate", _ROTATE, b"a" * (MAX_UPLOAD_BYTES + 1))
        self.assert_problem(response, 413, "file_too_large")

        chunks = (b"a" * 1024 for _ in range(10 * MAX_UPLOAD_BYTES // 1024))
        response = self.client.post(
            "/v1/tools/rotate",
            content=chunks,
            headers=AUTHORIZATION
            | {"Content-Type": "multipart/form-data; boundary=edge"},
        )
        self.assert_problem(response, 413, "file_too_large")
        self._assert_nothing_left()

    def test_refused(self) -> None:
        """The use case's answers are passed on, and nothing stays behind."""
        for error, status in (
            (not_found(), 404),
            (ApplicationError(ProblemCode.FILE_TOO_LARGE, "Large"), 413),
            (ApplicationError(ProblemCode.INVALID_PDF, "Bad"), 422),
            (ApplicationError(ProblemCode.INVALID_IMAGE, "Bad"), 422),
            (ApplicationError(ProblemCode.PAGE_OUT_OF_RANGE, "Bad"), 422),
        ):
            with self.subTest(code=error.code):
                self.tools.run.side_effect = error
                response = self._send("rotate", _ROTATE, b"a")
                self.assert_problem(response, status, error.code)
                self._assert_nothing_left()

    def test_too_many_at_once(self) -> None:
        """A user's requests share the space of their other transfers."""
        with self.app.state.services.spool.reserve(self.session.user_id):
            response = self._send("rotate", _ROTATE, b"a")

        self.assert_problem(response, 503, "unavailable")
        self.assertEqual(response.headers["retry-after"], "10")

    def _call(self, incoming: Sequence[Message], outgoing_limit: int) -> list[Message]:
        """Send a request whose client leaves, after so many messages of the answer."""
        sent: list[Message] = []

        async def call() -> None:
            waiting = iter(incoming)
            gone = asyncio.Event()

            async def receive() -> Message:
                message = next(waiting, None)
                if message is not None:
                    return message
                if outgoing_limit:
                    await gone.wait()
                return {"type": "http.disconnect"}

            async def send(message: Message) -> None:
                sent.append(message)
                if len(sent) == outgoing_limit:
                    gone.set()
                    # As a server with a full buffer: the rest is never sent.
                    await asyncio.sleep(60)

            scope: Scope = {
                "type": "http",
                "method": "POST",
                "path": "/v1/tools/rotate",
                "raw_path": b"/v1/tools/rotate",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"authorization", b"Bearer token"),
                    (b"content-type", b"multipart/form-data; boundary=edge"),
                ],
            }
            async with asyncio.timeout(10):
                await self.app(scope, receive, send)

        asyncio.run(call())
        return sent

    def _form(self) -> bytes:
        parts = (("options", json.dumps(_ROTATE)), ("files", "a" * 300_000))
        return b"".join(
            f'--edge\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{content}\r\n".encode()
            for name, content in parts
        )

    def test_client_leaves_while_sending(self) -> None:
        """What arrived is removed."""
        part: Message = {"type": "http.request", "body": self._form(), "more_body": True}

        sent = self._call([part], 0)

        self.assertEqual(sent[0]["status"], 499)
        self.tools.run.assert_not_called()
        self._assert_nothing_left()

    def test_client_leaves_while_working(self) -> None:
        """The tool is canceled, and has time to stop its process."""
        steps: list[str] = []

        async def work(*_: object) -> None:
            steps.append("started")
            try:
                await asyncio.sleep(60)
            finally:
                await asyncio.sleep(0)
                steps.append("stopped")

        self.tools.run.side_effect = work
        whole: Message = {"type": "http.request", "body": self._form() + b"--edge--"}

        sent = self._call([whole], 0)

        self.assertEqual(sent[0]["status"], 499)
        self.assertEqual(steps, ["started", "stopped"])
        self._assert_nothing_left()

    def test_client_leaves_while_receiving(self) -> None:
        """The new file is freed."""
        whole: Message = {"type": "http.request", "body": self._form() + b"--edge--"}

        sent = self._call([whole], 2)

        self.assertEqual(sent[0]["status"], 200)
        self.assertEqual(len(sent), 2)
        self._assert_nothing_left()

    def test_waits_only_for_the_end(self) -> None:
        """Other messages don't mean that the client left."""
        messages: list[Message] = [{"type": "http.request"}, {"type": "http.disconnect"}]

        async def receive() -> Message:
            return messages.pop(0)

        asyncio.run(tools._wait_until_gone(Request({"type": "http"}, receive)))

        self.assertEqual(messages, [])
